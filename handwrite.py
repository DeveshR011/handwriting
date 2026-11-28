#!/usr/bin/env python3
"""
handwrite.py -- turn a typed-up math solution into a natural-looking
"handwritten" PDF (ruled paper, handwriting font, subtle per-word jitter,
real typeset math via KaTeX with a light hand-drawn wobble).

Usage:
    python3 handwrite.py input.txt output.pdf
    python3 handwrite.py input.txt output.pdf --font kalam --seed 3
    python3 handwrite.py input.txt output.pdf --clean   # skip messy-paste cleanup
    python3 handwrite.py notes.pdf output.pdf           # rewrite a PDF's text
    python3 handwrite.py notes.pdf output.pdf --claude  # read the PDF with Claude (exact math)
    python3 handwrite.py input.txt output.pdf --custom-font MyHand.ttf --font-size 30

Fonts available (see fonts/): kalam (default), indieflower, patrickhand,
caveat, reeniebeanie, shadowsintolight, gochihand.
"""
import argparse
import base64
import html
import io
import json
import subprocess
import random
import sys
from pathlib import Path

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None

import clean as cleaner
import paper as paperlib
import pdf_text

HERE = Path(__file__).resolve().parent
FONT_DIR = HERE / "fonts"
KATEX_DIR = HERE / "assets" / "katex"
MARGIN_COLUMN = 76  # px from the page's left edge to the red margin line of generated paper

FONTS = {
    "kalam": {
        "family": "HandwritingFont",
        "regular": "Kalam-Regular.ttf",
        "bold": "Kalam-Bold.ttf",
    },
    "indieflower": {"family": "HandwritingFont", "regular": "IndieFlower-Regular.ttf"},
    "patrickhand": {"family": "HandwritingFont", "regular": "PatrickHand-Regular.ttf"},
    "caveat": {"family": "HandwritingFont", "regular": "Caveat-Variable.ttf"},
    "reeniebeanie": {"family": "HandwritingFont", "regular": "ReenieBeanie-Regular.ttf"},
    "shadowsintolight": {"family": "HandwritingFont", "regular": "ShadowsIntoLight-Regular.ttf"},
    "gochihand": {"family": "HandwritingFont", "regular": "GochiHand-Regular.ttf"},
}


def font_vmetrics(path: str):
    """(ascent, descent, unitsPerEm) for a font file, used to land the first
    line's baseline exactly on the paper's first ruled line."""
    from fontTools.ttLib import TTFont
    f = TTFont(path, fontNumber=0)
    upem = f["head"].unitsPerEm
    asc, desc = f["hhea"].ascent, -f["hhea"].descent
    if not asc:
        asc, desc = f["OS/2"].sTypoAscender, -f["OS/2"].sTypoDescender
    return asc, desc, upem


def paper_layout(paper_path: str, font_path: str, font_size: int):
    """Work out the CSS geometry needed to write onto a supplied ruled page:
    page size, line-height matching the rules, and the top/left padding that
    puts the first baseline on the first rule and clears the margin rule."""
    path = Path(paper_path)
    img = paperlib.load_page(path)
    rules = paperlib.detect_rules(img)

    page_w_in, page_h_in = 8.5, 11.0
    if path.suffix.lower() == ".pdf":
        out = subprocess.run(["pdfinfo", str(path)], capture_output=True, text=True).stdout
        m = _re.search(r"Page size:\s+([\d.]+) x ([\d.]+) pts", out)
        if m:
            page_w_in, page_h_in = float(m.group(1)) / 72.0, float(m.group(2)) / 72.0
    else:
        w, h = img.size
        page_h_in = page_w_in * h / w

    px_per_in = 96.0  # CSS px
    page_w_css, page_h_css = page_w_in * px_per_in, page_h_in * px_per_in

    if not rules["line_spacing_frac"]:
        return None, rules

    line_height = rules["line_spacing_frac"] * page_h_css
    first_line = rules["first_line_frac"] * page_h_css

    asc, desc, upem = font_vmetrics(font_path)
    content_h = font_size * (asc + desc) / upem
    half_leading = (line_height - content_h) / 2.0
    baseline_in_box = half_leading + font_size * asc / upem
    pad_top = first_line - baseline_in_box

    if rules["margin_x_frac"] is not None:
        pad_left = rules["margin_x_frac"] * page_w_css + 14
    else:
        pad_left = 0.09 * page_w_css

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    bg_b64 = base64.b64encode(buf.getvalue()).decode()

    return {
        "page_w_in": page_w_in, "page_h_in": page_h_in,
        "line_height": line_height, "pad_top": max(pad_top, 0),
        "pad_left": pad_left, "bg_b64": bg_b64,
    }, rules


def first_rule_offset(font_path, font_size: int, line_height: int) -> float:
    """Top padding that lands the first baseline on a rule of the *generated*
    ruled paper.

    The generated background paints its rule in the last pixel of each
    line-height band, so rule centres sit half a pixel above each multiple of
    the spacing. Without this the writing keeps the right pitch but sits at the
    wrong phase, floating a constant distance above every rule. It is the same
    correction paper_layout() already makes for a supplied page.
    """
    asc, desc, upem = font_vmetrics(str(font_path))
    content_h = font_size * (asc + desc) / upem
    baseline_in_box = (line_height - content_h) / 2.0 + font_size * asc / upem
    return (line_height - 0.5 - baseline_in_box) % line_height


def _face(family: str, path: str) -> str:
    b64 = base64.b64encode(Path(path).read_bytes()).decode()
    return f"""
@font-face {{
  font-family: '{family}';
  src: url(data:font/ttf;base64,{b64}) format('truetype');
  font-weight: 400 700;
}}"""


def font_face_css(font_key: str, custom_font_path: str = None,
                  custom_font_b_path: str = None, custom_font_c_path: str = None,
                  custom_font_d_path: str = None) -> str:
    if custom_font_path:
        css = _face("HandwritingFont", custom_font_path)
        if custom_font_b_path:
            css += _face("HandwritingFontB", custom_font_b_path)
        for suffix, path in [('C', custom_font_c_path), ('D', custom_font_d_path)]:
            if path:
                css += _face('HandwritingFont' + suffix, path)
        return css
    spec = FONTS[font_key]
    family = spec["family"]
    parts = []
    reg_path = FONT_DIR / spec["regular"]
    reg_b64 = base64.b64encode(reg_path.read_bytes()).decode()
    parts.append(f"""
@font-face {{
  font-family: '{family}';
  src: url(data:font/ttf;base64,{reg_b64}) format('truetype');
  font-weight: 400;
}}""")
    if "bold" in spec:
        bold_path = FONT_DIR / spec["bold"]
        bold_b64 = base64.b64encode(bold_path.read_bytes()).decode()
        parts.append(f"""
@font-face {{
  font-family: '{family}';
  src: url(data:font/ttf;base64,{bold_b64}) format('truetype');
  font-weight: 700;
}}""")
    return "\n".join(parts)


# ---------------------------------------------------------------------------
# Jitter: wrap each word in a span with a small deterministic random
# rotation / vertical offset / ink-tone variation so it doesn't read as a
# uniform digital font block.
# ---------------------------------------------------------------------------

def vary_chars(word: str, rng: random.Random, two_variants: bool) -> str:
    """With a second handwriting variant available, randomly pick which
    version of each letter to use, so repeated letters in a word aren't
    identical stamps of each other."""
    families = two_variants if isinstance(two_variants, list) else (['', 'B'] if two_variants else [''])
    return ''.join(f'<span style="font-family:HandwritingFont{rng.choice(families)},HandwritingFont">{html.escape(ch)}</span>' for ch in word) if len(families) > 1 else html.escape(word)


def jitter_text(text: str, rng: random.Random, jitter: bool,
                two_variants: bool = False) -> str:
    if not text:
        return ""
    out = []
    # keep leading/trailing whitespace of the segment intact
    for tok in re_split_keep_spaces(text):
        if tok.strip() == "":
            out.append(html.escape(tok))
            continue
        inner = vary_chars(tok, rng, two_variants)
        if not jitter:
            out.append(f'<span class="w">{inner}</span>')
            continue
        rot = rng.uniform(-0.7, 0.7)
        dy = rng.uniform(-0.7, 0.7)
        dark = rng.uniform(0.78, 1.0)
        out.append(
            f'<span class="w" style="display:inline-block;'
            f'transform:rotate({rot:.2f}deg) translateY({dy:.2f}px);'
            f'opacity:{dark:.2f}">{inner}</span>'
        )
    return "".join(out)


import re as _re


def re_split_keep_spaces(text: str):
    return _re.findall(r'\S+|\s+', text)


# ---------------------------------------------------------------------------
# HTML building
# ---------------------------------------------------------------------------

_ROWS_ENV = _re.compile(r'\\(begin|end)\{([a-zA-Z]+\*?)\}')
_ROW_SPACED = {'matrix', 'bmatrix', 'pmatrix', 'Bmatrix', 'vmatrix', 'Vmatrix', 'array', 'cases'}
_FRACTION = _re.compile(r'\\[dt]?frac(?![a-zA-Z])')
_DISPLAY_FRACTION = _re.compile(r'\\dfrac(?![a-zA-Z])')


def space_fraction_rows(latex: str) -> str:
    """Open up the rows of a matrix (array, cases) next to a row of fractions.

    TeX stacks such rows with no gap, so one row's denominators touch the next
    row's numerators; handwritten digits fill their boxes more than typeset
    ones and run into each other. "\\\\[gap]" between those rows adds about a
    third of an em. (The gap only deepens a row to gap + 0.36em, the array
    strut: a row of \\dfrac is already 0.69em deep, a row of \\frac 0.35em.)
    """
    def body_end(start):
        """Index of the matching \\end, counting nested environments."""
        depth = 1
        for match in _ROWS_ENV.finditer(latex, start):
            depth += 1 if match.group(1) == 'begin' else -1
            if depth == 0:
                return match.start()
        return None

    def rows(body):
        """Split at top-level \\\\ (outside braces and nested environments)."""
        parts, depth, start, i = [], 0, 0, 0
        while i < len(body):
            if body.startswith('\\begin{', i):
                depth += 1
            elif body.startswith('\\end{', i):
                depth -= 1
            elif body[i] == '{':
                depth += 1
            elif body[i] == '}':
                depth -= 1
            elif body.startswith('\\\\', i) and depth == 0:
                parts.append(body[start:i])
                start = i = i + 2
                continue
            elif body[i] == '\\':
                i += 1  # skip the escaped character (\{, \}, \\ handled above)
            i += 1
        parts.append(body[start:])
        return parts

    out, position = [], 0
    for match in _ROWS_ENV.finditer(latex):
        if match.start() < position or match.group(1) != 'begin' or match.group(2) not in _ROW_SPACED:
            continue
        end = body_end(match.end())
        if end is None:
            break
        body = latex[match.end():end]
        parts = rows(body)
        joined = parts[0]
        for above, below in zip(parts, parts[1:]):
            spaced = not below.lstrip().startswith('[') and (
                _FRACTION.search(above) or _FRACTION.search(below))
            gap = ('[0.7em]' if _DISPLAY_FRACTION.search(above) else
                   '[0.35em]' if _FRACTION.search(above) else '[0.2em]')
            joined += ('\\\\' + gap if spaced else '\\\\') + below
        out.append(latex[position:match.end()] + space_fraction_rows(joined))
        position = end
    return ''.join(out) + latex[position:]


def render_segments(segments, rng, jitter, two_variants=False):
    out = []
    for seg in segments:
        if seg[0] == "text":
            out.append(jitter_text(seg[1], rng, jitter, two_variants))
        elif seg[0] == "label":
            out.append(f'<span class="label">{jitter_text(seg[1], rng, jitter, two_variants)}</span>')
        else:  # math
            latex = html.escape(space_fraction_rows(seg[1]), quote=True)
            out.append(f'<span class="math-src" data-tex="{latex}"></span>')
    return "".join(out)


HAND_MATH_CSS = """
.katex {{ font-size: {math_scale}em !important; }}
.hand-glyph {{ font-style: normal !important; }}
.hand-bracket, .hand-vector-arrow {{ overflow: visible; pointer-events: none; }}
"""


def font_resources(font_key, paths):
    """Embed coverage and optional sample geometry so saved HTML is self-contained."""
    from fontTools.ttLib import TTFont
    resources = {}
    available = [(suffix, path) for suffix, path in paths if path]
    if not available:
        available = [('', FONT_DIR / FONTS[font_key]['regular'])]
    for suffix, path in available:
        path = Path(path)
        with TTFont(path) as font:
            coverage = ''.join(chr(code) for code in sorted(font.getBestCmap()))
            radical = None
            glyph_name = font.getBestCmap().get(ord('√'))
            if glyph_name:
                from fontTools.pens.boundsPen import BoundsPen
                from fontTools.pens.svgPathPen import SVGPathPen
                glyphs = font.getGlyphSet()
                bounds = BoundsPen(glyphs)
                outline = SVGPathPen(glyphs)
                glyphs[glyph_name].draw(bounds)
                glyphs[glyph_name].draw(outline)
                if bounds.bounds:
                    radical = {'path': outline.getCommands(), 'bounds': bounds.bounds}
        profile_path = path.with_suffix('.handwriting.json')
        profile = json.loads(profile_path.read_text(encoding='utf-8')) if profile_path.exists() else None
        resources['HandwritingFont' + suffix] = {'coverage': coverage, 'profile': profile,
                                               'radical': radical}
    return resources


def build_html(blocks, font_key: str, seed: int, jitter: bool, custom_font_path: str = None,
               font_size: int = 22, line_height: int = 40, hand_math: bool = False,
               math_scale: float = 1.0, custom_font_b_path: str = None,
               paper: dict = None, hand_delims: bool = True,
               custom_font_c_path: str = None, custom_font_d_path: str = None,
               bracket_stroke_scale: float = 1.0) -> str:
    if not 0 < bracket_stroke_scale < float('inf'):
        raise ValueError('bracket_stroke_scale must be a finite positive number')
    resources = font_resources(font_key, [('', custom_font_path), ('B', custom_font_b_path),
                                        ('C', custom_font_c_path), ('D', custom_font_d_path)])
    rng = random.Random(seed)
    two_variants = [''] + [suffix for suffix, path in [('B', custom_font_b_path), ('C', custom_font_c_path), ('D', custom_font_d_path)] if path] if custom_font_path else ['']
    body_parts = []
    groups = blocks if blocks and blocks[0][0] == 'problem_group' else cleaner.group_problems(blocks)
    for index, (_, children) in enumerate(groups):
        # A group that is only a heading (a title, "Part B") is kept with the
        # group after it when pages are filled.
        heading_only = (len(children) == 1 and children[0][0] == 'para' and all(
            kind == 'label' or not value.strip() for kind, value, *_ in children[0][1]))
        keep = ' data-keep-with-next="true"' if heading_only else ''
        body_parts.append(f'<div class="problem-block" data-problem="{index + 1}"{keep}>')
        for block in children:
            if block[0] == 'para':
                body_parts.append(f'<div class="para">{render_segments(block[1], rng, jitter, False)}</div>')
            elif block[0] == 'display_math':
                latex = html.escape(space_fraction_rows(block[1]), quote=True)
                body_parts.append(f'<div class="display-math-src" data-tex="{latex}"></div>')
        body_parts.append('</div>')
    body_html = "\n".join(body_parts)

    face_css = font_face_css(font_key, custom_font_path, custom_font_b_path, custom_font_c_path, custom_font_d_path)
    family = "HandwritingFont" if custom_font_path else FONTS[font_key]["family"]

    # Handwritten stretchy delimiters need a custom font to take glyphs from,
    # and the font's own vertical metrics to place them.
    hand_delims_on = False
    font_asc, font_upem = 800, 1000
    if custom_font_path:
        try:
            font_asc, _, font_upem = font_vmetrics(custom_font_path)
            if hand_math and hand_delims:
                hand_delims_on = True
        except Exception:
            pass

    if paper:
        line_height = int(round(paper["line_height"]))
        page_css = (f'@page {{ size: {paper["page_w_in"]:.3f}in {paper["page_h_in"]:.3f}in; '
                    f'margin: 0; }}')
        body_bg_css = (
            f'  background-image: url(data:image/png;base64,{paper["bg_b64"]});\n'
            f'  background-size: 100% auto;\n'
            f'  background-repeat: repeat-y;\n'
            f'  padding: {paper["pad_top"]:.1f}px 48px 40px {paper["pad_left"]:.1f}px;\n'
        )
    else:
        page_css = "@page { size: Letter; margin: 0; }"
        body_bg_css = None

    page_width = paper['page_w_in'] * 96 if paper else 816
    page_height = paper['page_h_in'] * 96 if paper else 1056
    if paper:
        base_top = paper['pad_top']
    else:
        base_top = first_rule_offset(
            custom_font_path or FONT_DIR / FONTS[font_key]['regular'],
            font_size, line_height)
    # The rules and margin line of generated paper are drawn per page by
    # drawRules() in layout.js.
    body_paint = body_bg_css if body_bg_css else """  padding: var(--top-pad) 110px 60px calc(var(--margin-col) + 28px);
  background-color: #fbf9f2;"""
    hand_math_css = ""
    if hand_math:
        hand_math_css = HAND_MATH_CSS.format(
            family=family, math_scale=f"{math_scale:.3f}",
            math_unscale=f"{1.0 / math_scale:.3f}",
        )

    return f"""<!doctype html>
<html>
<head>
<meta charset="utf-8">
<link rel="stylesheet" href="{KATEX_DIR / 'katex.min.css'}">
<style>
{face_css}

:root {{
  --line-height: {line_height}px;
  --top-pad: 90px;
  --margin-col: {MARGIN_COLUMN}px;
}}

* {{ box-sizing: border-box; }}

html, body {{
  margin: 0;
  padding: 0;
  background: #f7f4ec;
}}

body {{
  font-family: '{family}', cursive;
  font-size: {font_size}px;
  line-height: var(--line-height);
  color: #1a2e6b;
}}
.page, #source {{
  width: {page_width}px;
{body_paint}
  padding-right: 56px;
}}
.page {{ height: {page_height}px; break-after: page; display: flow-root; position: relative; z-index: 0; }}
.rules {{ position: absolute; left: 0; top: 0; z-index: -1; pointer-events: none; }}
.page:last-child {{ break-after: auto; }}
#source {{ position:absolute; left:-20000px; top:0; }}
.problem-block {{ display: flow-root; }}
.hand-line {{ white-space: nowrap; min-height: var(--line-height); transform-origin: left center; }}
.w, .math-src {{ display: inline-block; }}
.katex-display {{ margin: 0; text-align: left; }}
.katex-display > .katex {{ text-align: left; }}
.katex-display .katex-html {{ display: inline-block !important; width: max-content; }}


.label {{
  font-weight: 700;
}}

.para {{ margin: 0; }}
.para + .para {{ margin-top: 2px; }}

.display-math-src {{
  display: block;
  margin: 3px 0 5px 12px;
}}

.math-src, .display-math-src {{
  filter: url(#wobble);
}}

.katex {{ font-size: 1.05em; color: #1a2e6b; }}

{hand_math_css}

{page_css}
</style>
</head>
<body>
<svg width="0" height="0" style="position:absolute">
  <filter id="wobble" x="-20%" y="-20%" width="140%" height="140%">
    <feTurbulence type="fractalNoise" baseFrequency="0.015 0.04" numOctaves="2" seed="4" result="noise"/>
    <feDisplacementMap in="SourceGraphic" in2="noise" scale="1.6"/>
  </filter>
</svg>
<div id="source">{body_html}</div>
<script src="{KATEX_DIR / 'katex.min.js'}"></script>
<script>
  window.__renderDone = false;
  document.querySelectorAll('.math-src').forEach(function(el) {{
    try {{
      katex.render(el.dataset.tex, el, {{displayMode: false, throwOnError: false}});
    }} catch (e) {{ el.textContent = el.dataset.tex; }}
  }});
  document.querySelectorAll('.display-math-src').forEach(function(el) {{
    try {{
      katex.render(el.dataset.tex, el, {{displayMode: true, throwOnError: false}});
    }} catch (e) {{ el.textContent = el.dataset.tex; }}
  }});

  // Everything below measures rendered geometry (glyph ink extents, block
  // widths, line positions), so it has to wait until the webfonts are
  // actually loaded -- otherwise canvas metrics fall back to a default face
  // and come out wrong.
  // document.fonts.ready can resolve before the browser has even requested a
  // face it hasn't laid out yet, which makes canvas metrics silently fall back
  // to a default font. Load every family we're about to measure explicitly.
  function withFontsLoaded(cb) {{
    var fams = ['HandwritingFont', 'HandwritingFontB', 'HandwritingFontC', 'HandwritingFontD', 'KaTeX_Main', 'KaTeX_Math'];
    document.querySelectorAll('.katex .delimsizing').forEach(function (el) {{
      var f = getComputedStyle(el).fontFamily.split(',')[0].replace(/["']/g, '').trim();
      if (f && fams.indexOf(f) < 0) fams.push(f);
    }});
    var jobs = fams.map(function (f) {{
      try {{ return document.fonts.load("100px '" + f + "'", '[]{{}}()|x'); }}
      catch (e) {{ return Promise.resolve(); }}
    }});
    Promise.all(jobs).then(function () {{ return document.fonts.ready; }})
      .then(cb).catch(cb);
  }}
  withFontsLoaded(function () {{

  var layoutConfig = {json.dumps({'seed': seed, 'jitter': jitter, 'lineHeight': line_height, 'pageHeight': page_height, 'pageWidth': page_width, 'baseTop': base_top, 'rules': not paper, 'marginColumn': MARGIN_COLUMN})};
  const handwritingConfig = {json.dumps({'resources': resources, 'seed': seed, 'handMath': hand_math, 'handDelims': bool(custom_font_path and hand_math and hand_delims), 'bracketStrokeScale': bracket_stroke_scale})};
  var delimiterConfig = {json.dumps({'enabled': hand_delims_on, 'variants': ['HandwritingFont' + x for x in two_variants], 'seed': seed, 'fontAscent': font_asc, 'fontUpem': font_upem})};

  {(HERE / 'random.js').read_text(encoding='utf-8')}
  {(HERE / 'delimiters.js').read_text(encoding='utf-8')}
  {(HERE / 'layout.js').read_text(encoding='utf-8')}
  {(HERE / 'handwriting.js').read_text(encoding='utf-8')}

  decorateProse();
  prepareEquations();
  splitWideInlineMath();
  document.querySelectorAll('.math-src, .display-math-src').forEach(root => decorateMath(root));
  applyHandDelimiters();

  alignMathToRules();
  paginate();
  auditHandwriting();
  window.__renderDone = true;
  }});
</script>
</body>
</html>
"""


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("input", help="input text/markdown/LaTeX file, or a PDF with selectable text")
    ap.add_argument("output", help="output PDF path")
    ap.add_argument("--font", choices=list(FONTS.keys()), default="kalam")
    ap.add_argument("--custom-font", metavar="PATH", help="use your own .ttf (e.g. one built from your handwriting) instead of --font")
    ap.add_argument("--paper", metavar="PATH", help="write onto this ruled page (PDF or image) instead of the generated ruled paper")
    ap.add_argument("--custom-font-b", metavar="PATH", help="second variant of your handwriting; characters alternate between the two")
    ap.add_argument("--font-size", type=int, default=None, help="body text size in px (default 22; custom fonts often want more)")
    ap.add_argument("--hand-math", action="store_true", help="render the math in the handwriting font too (KaTeX still does the layout)")
    ap.add_argument("--no-hand-delims", action="store_true", help="keep KaTeX's brackets instead of your handwritten ones (only relevant with --hand-math)")
    ap.add_argument("--math-scale", type=float, default=1.0, help="size of hand-rendered math relative to the writing (default 1.0, the same size)")
    ap.add_argument("--line-height", type=int, default=40, help="ruled line spacing in px (default 40)")
    ap.add_argument("--seed", type=int, default=1, help="random seed for jitter (change for a different look)")
    ap.add_argument("--clean", action="store_true", help="input is already clean LaTeX/Markdown -- skip messy-paste cleanup")
    ap.add_argument("--no-jitter", action="store_true", help="disable per-word jitter (uniform font look)")
    ap.add_argument("--keep-html", metavar="PATH", help="also save the intermediate HTML for inspection")
    ap.add_argument('--custom-font-c', metavar='PATH')
    ap.add_argument('--custom-font-d', metavar='PATH')
    ap.add_argument('--bracket-stroke-scale', type=float, default=1.0, help='bracket pen width relative to nearby handwriting (default 1.0)')
    ap.add_argument('--analyze', action='store_true', help='print measured layout report and save JSON beside PDF')
    ap.add_argument('--claude', action='store_true', help='read a PDF input with Claude vision for exact math (sends page images to the Anthropic API; needs ANTHROPIC_API_KEY)')
    ap.add_argument('--save-transcript', metavar='PATH', help='with a PDF input, also save the text it was read as, for editing and re-rendering')
    ap.add_argument('--photo', action='store_true', help='make the pages look like phone-camera photos of the paper (darker, uneven light, slight bend and tilt; the text is no longer selectable)')
    args = ap.parse_args()
    if any([args.custom_font_b, args.custom_font_c, args.custom_font_d]) and not args.custom_font:
        ap.error('alternate fonts require --custom-font')
    if not 0 < args.bracket_stroke_scale < float('inf'):
        ap.error('bracket stroke scale must be finite and positive')
    if args.line_height <= 0 or (args.font_size is not None and args.font_size <= 0):
        ap.error('font size and line height must be positive')

    if args.font_size is None and not args.paper:
        args.font_size = 22

    from_pdf = Path(args.input).suffix.lower() == '.pdf'
    if args.claude and not from_pdf:
        ap.error('--claude reads PDF inputs only')
    if from_pdf and args.claude:
        import claude_reader
        try:
            raw, usage = claude_reader.transcribe_pdf(
                args.input, progress=lambda done, total: print(
                    f'Claude: {done}/{total} pages', file=sys.stderr))
        except claude_reader.TranscriptionError as error:
            sys.exit(f'Error: {error}')
        print(f'Claude used {usage.input_tokens:,} input + {usage.output_tokens:,} output '
              f'tokens (about ${usage.cost:.2f}).', file=sys.stderr)
    elif from_pdf:
        try:
            raw = pdf_text.extract_text(args.input)
        except pdf_text.PdfTextError as error:
            sys.exit(f'Error: {error}')
    else:
        raw = Path(args.input).read_text(encoding='utf-8-sig')
    if from_pdf and args.save_transcript:
        Path(args.save_transcript).write_text(raw, encoding='utf-8')

    # PDF text is already clean prose; the messy-paste heuristics would only
    # drop lines of it that happen to look like flattened math.
    if args.clean or from_pdf:
        text = raw
        notes = []
    else:
        text, notes = cleaner.clean_messy_text(raw)

    if notes:
        print("Cleanup notes:", file=sys.stderr)
        for n in notes:
            flag = "  [!] " if n.startswith("WARNING") else "  - "
            print(flag + n, file=sys.stderr)

    font_for_metrics = args.custom_font or str(FONT_DIR / FONTS[args.font]["regular"])

    paper = None
    if args.paper:
        font_size = args.font_size
        if font_size is None:
            # Size the writing to the paper: aim for an x-height around 40% of
            # the rule spacing, but never let ascender+descender overrun the
            # spacing by more than a little.
            probe, rules0 = paper_layout(args.paper, font_for_metrics, 22)
            if probe:
                asc, desc, upem = font_vmetrics(font_for_metrics)
                lh = probe["line_height"]
                font_size = int(round(min(0.40 * lh / 0.341, 1.15 * lh * upem / (asc + desc))))
                print(f"Auto font size for this paper: {font_size}px "
                      f"(rule spacing {lh:.1f}px)", file=sys.stderr)
            else:
                font_size = 22
        args.font_size = font_size
        paper, rules = paper_layout(args.paper, font_for_metrics, args.font_size)
        print(paperlib.describe(rules), file=sys.stderr)
        if paper is None:
            print("  -> using the generated ruled paper instead.", file=sys.stderr)

    blocks = cleaner.parse_blocks(text, grouped=True)
    html_doc = build_html(blocks, args.font, args.seed, jitter=not args.no_jitter,
                          custom_font_path=args.custom_font,
                          font_size=args.font_size, line_height=args.line_height,
                          hand_math=args.hand_math, math_scale=args.math_scale,
                          custom_font_b_path=args.custom_font_b, paper=paper,
                          hand_delims=not args.no_hand_delims,
                          custom_font_c_path=args.custom_font_c, custom_font_d_path=args.custom_font_d,
                          bracket_stroke_scale=args.bracket_stroke_scale)

    html_path = Path(args.keep_html) if args.keep_html else (HERE / "output" / "_render.html")
    html_path.parent.mkdir(parents=True, exist_ok=True)
    html_path.write_text(html_doc, encoding='utf-8')

    if sync_playwright is None:
        sys.exit(
            "Error: Playwright is required to render PDF output.\n"
            "Please install it by running:\n"
            "    pip install playwright"
        )

    with sync_playwright() as p:
        try:
            browser = p.chromium.launch(args=["--no-sandbox"])
        except Exception:
            # Fallback to system Google Chrome if playwright's chromium isn't installed
            browser = p.chromium.launch(args=["--no-sandbox"], channel="chrome")
        page = browser.new_page()
        page.goto(html_path.resolve().as_uri())
        page.wait_for_function("window.__renderDone === true")
        page.wait_for_timeout(150)
        report = page.evaluate('window.__layoutReport')
        if args.analyze:
            report_path = Path(args.output).with_suffix('.layout.json')
            report_path.parent.mkdir(parents=True, exist_ok=True)
            report_path.write_text(json.dumps(report, indent=2), encoding='utf-8')
            print(json.dumps(report, indent=2))
        if report['warnings']:
            print('Layout warnings: ' + '; '.join(report['warnings']), file=sys.stderr)
        Path(args.output).parent.mkdir(parents=True, exist_ok=True)
        page.pdf(path=args.output, print_background=True, prefer_css_page_size=True)
        browser.close()

    if args.photo:
        import photo_effect
        photo_effect.photograph_pdf(args.output, args.output, seed=args.seed)
    print(f"Wrote {args.output}")


if __name__ == "__main__":
    main()
