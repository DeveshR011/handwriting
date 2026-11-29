# Handwriting

[![Tests](https://github.com/DeveshR011/handwriting/actions/workflows/tests.yml/badge.svg)](https://github.com/DeveshR011/handwriting/actions/workflows/tests.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue)

Turn typed notes, LaTeX math and PDFs into handwritten pages on ruled notebook
paper: in a handwriting font or your own handwriting, with real fractions,
matrices and row reductions, and, if you like, looking like you photographed
each page with your phone.

| Clean output | With the phone-photo look (`--photo`) |
|---|---|
| ![A page rendered in handwriting on ruled paper](docs/images/sample-clean.png) | ![The same page made to look like a phone photo](docs/images/sample-photo.jpg) |

> Based on **[handwriting](https://github.com/Bigyan1313/handwriting)** by
> **Bigyan Dhakal** ([Bigyan1313](https://github.com/Bigyan1313)). See [Credits](#credits).

## Features

- **Math that is actually handwritten.** KaTeX lays out fractions, matrices,
  augmented matrices, row operations and boxed answers; the characters,
  brackets, square roots and vector arrows are then swapped for handwriting.
- **Your own handwriting.** Add any handwriting `.ttf`, or build a font from
  your own samples. Up to four variants of one hand alternate, so repeated
  letters are never identical stamps.
- **PDFs in.** Open a PDF and its pages are transcribed into editable text and
  LaTeX, including math the PDF only draws, or read from its own text layer.
- **Writing that sits on the lines.** Evenly ruled pages; every line of writing
  rests on a rule, and fractions and matrices fit between the rules without
  running into the lines around them.
- **Layout like a person's.** Long formulas break where you would break them by
  hand, problems follow one another down the page, and headings stay with what
  follows.
- **A phone-photo finish.** Darker, warmer, unevenly lit pages with a slight
  bend, paper grain and camera noise.
- **Reproducible and local.** The same input and `--seed` give the same PDF.
  Everything runs on your computer, except PDFs you choose to send for
  transcription.

## How it works

```mermaid
flowchart TD
    notes["Typed notes<br/>.txt .md .tex"] --> editor
    pdf["A PDF"] --> read{"AI reading<br/>turned on?"}
    read -->|yes| vision["Page images go to the<br/>Anthropic API and come<br/>back as text + LaTeX"]
    read -->|no| layer["The PDF's own<br/>text layer"]
    vision --> editor["Editor<br/>check and fix the text"]
    layer --> editor
    editor --> parse["clean.py<br/>prose and math blocks"]
    parse --> html["handwrite.py<br/>one self-contained HTML page"]
    html --> chromium["Headless Chromium<br/>typeset, handwrite, lay out"]
    chromium --> photo{"Phone-photo<br/>look?"}
    photo -->|yes| finish["photo_effect.py<br/>light, bend, grain, camera"]
    photo -->|no| done(["Handwritten PDF"])
    finish --> done
```

The renderer does not guess how big things are. It builds one HTML page with
everything embedded (fonts, KaTeX, your text, the settings), opens it in
headless Chromium, and makes every line-break and page-break decision from the
geometry Chromium actually rendered. The measurements come back to Python as a
report, which is where warnings and `--analyze` come from.

```mermaid
sequenceDiagram
    participant P as handwrite.py
    participant C as Headless Chromium
    P->>C: HTML with fonts, KaTeX, text and settings embedded
    Note over C: KaTeX typesets every formula
    Note over C: handwriting.js and delimiters.js swap in<br/>your letters, brackets, roots and arrows
    Note over C: layout.js measures the real ink, wraps wide formulas,<br/>puts the writing on the rules and fills the pages
    C-->>P: layout report (warnings, page fill, missing glyphs)
    P->>C: print to PDF
    C-->>P: the PDF
```

More detail, and the reasoning behind the design, is in
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Install

You need Python 3.10 or newer.

```sh
git clone https://github.com/DeveshR011/handwriting.git
cd handwriting
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
python -m pip install -r requirements.txt
python -m playwright install chromium
```

The desktop app uses Tkinter. If your Python does not include it, install your
system's Tkinter package (for example `python3-tk` on Debian/Ubuntu). Writing
onto your own PDF paper (`--paper`) also needs Poppler's `pdfinfo` and
`pdftoppm` on your `PATH`.

## Use the app

```sh
python app.py
```

1. Paste text into the editor, or click **Open text / math / PDF file…**.
2. Pick a handwriting style, or click **Add .ttf font…** to use one you have.
3. Choose the options:
   - **Use handwriting for math characters**: math in your handwriting
     (symbols your font lacks stay typeset).
   - **Make it look like phone photos of the pages**: the photo finish (on by
     default).
   - **Clean up duplicated text from a messy paste**: see [Input](#input).
4. Click **Save handwritten PDF…**, then **Open PDF**.

### Opening a PDF

A PDF is loaded into the editor first, so you can check and fix it before
saving. It can be read two ways:

- **With AI transcription** (the **Read PDFs with Claude** box, on by default):
  each page is sent as an image to the Anthropic API, which writes it back as
  text with LaTeX: matrices, fractions, boxed answers, row operations and
  symbols such as `→ ⇒ ∴`, including ones the PDF only draws as shapes.
  Scanned PDFs work too. Pages leave your computer and are billed to your API
  key; the status line shows the tokens used and an approximate cost. The key
  comes from `ANTHROPIC_API_KEY`, or the app asks for it and can save it in
  `~/.handwriting/anthropic_api_key`. The model is told to transcribe, never to
  correct or solve, but check the result before you submit it.
- **From the PDF's own text** (box unticked, or no key): read locally. Lines are
  joined back into paragraphs and page numbers dropped, but anything the PDF
  draws rather than types (matrix brackets, fraction bars, roots, many symbols)
  is missing, and the app warns you about it. The PDF needs selectable text.

## Command line

```sh
python handwrite.py notes.txt notes.pdf
```

| Option | What it does |
|---|---|
| `--font kalam` | Bundled style: `kalam` (default), `indieflower`, `patrickhand`, `caveat`, `reeniebeanie`, `shadowsintolight`, `gochihand` |
| `--custom-font A.ttf` | Write in your own font; add `--custom-font-b/-c/-d` for alternate versions of the same hand |
| `--hand-math` | Write the math in the handwriting too (KaTeX still does the layout) |
| `--photo` | The phone-photo finish (pages become images; text is no longer selectable) |
| `--font-size 28` / `--line-height 41` | Writing size and rule spacing in px |
| `--math-scale 1.0` | Math size relative to the writing |
| `--paper page.pdf` | Write onto your own ruled page (PDF or image) |
| `--seed 7` | A different handwriting "pass"; the same seed gives the same PDF |
| `--clean` | Input is already clean Markdown/LaTeX: skip the messy-paste cleanup |
| `--no-jitter` | No per-word wobble |
| `--claude` / `--save-transcript t.txt` | For a PDF input: transcribe it with the Anthropic API, and keep the text it read |
| `--no-hand-delims` | Keep typeset brackets instead of handwritten ones |
| `--bracket-stroke-scale 0.8` | Pen weight of handwritten brackets |
| `--analyze` | Print the measured layout report and save it as `.layout.json` |
| `--keep-html out.html` | Keep the intermediate HTML for debugging |

`python handwrite.py --help` lists everything. A PDF can be the input too
(`python handwrite.py notes.pdf out.pdf`); its text layer is used unless you
add `--claude`.

### Writing onto your own ruled page

```sh
python handwrite.py notes.txt out.pdf --paper my_goodnotes_page.pdf \
  --custom-font Hand-A.ttf --custom-font-b Hand-B.ttf --hand-math
```

`--paper` takes a ruled page (a PDF or an image, for example exported from
GoodNotes), finds its ruled lines and margin automatically, matches the line
spacing, lands the first line of writing on the first rule, and picks a font
size to suit (override with `--font-size`).

## Input

Write prose as plain text, inline math as `$...$`, and displayed math as
`$$...$$` or a fenced `math` block:

```text
Q1. Solve the quadratic.
The area of a circle is $A = \pi r^2$.

$$
x = \frac{-b \pm \sqrt{b^2 - 4ac}}{2a}
$$
```

Label problems explicitly (`Q1.`, `Problem 1`, `1.4 #14`, `1.`) so they are
laid out as problems; a heading on a line of its own, such as `# Part B`,
always starts on the same page as what follows it. Input files are UTF-8
`.txt`, `.md` or `.tex` with prose and LaTeX snippets, not full LaTeX
documents (`\documentclass`, packages) or full Markdown.

**Messy-paste cleanup** (the default on the command line; `--clean` turns it
off) repairs text copied out of a page that shows math both as an image and as
a flattened plain-text fallback: fenced `math` blocks are trusted as LaTeX,
duplicated fallbacks are stripped and debris lines dropped. It is heuristic,
so it prints what it changed and flags lines it is unsure of. Clean input is
always more reliable.

## Page layout

```mermaid
flowchart TD
    a["Typeset every formula with KaTeX"] --> b["Swap in handwritten glyphs,<br/>brackets, roots and arrows"]
    b --> c["Split formulas wider than the line:<br/>after a quad or list comma, before = or an arrow,<br/>after a comma, before a +"]
    c --> d["Give each formula whole ruled lines:<br/>baseline on a rule, or its middle on a rule<br/>when that is more compact"]
    d --> e["Break prose into lines from measured widths<br/>(at most 11 words a line)"]
    e --> f["Fill pages: problems a blank rule apart,<br/>1-2 blank rules at the top of a page,<br/>headings kept with what follows"]
    f --> g["Report: page fill, overwide math,<br/>characters the font lacks"]
```

- **On the rules.** The rules are evenly spaced lines drawn on every page, and
  every line of writing sits on one. A displayed formula takes whole lines and
  is written as on paper: its baseline on a rule, or its middle on a rule when
  that saves a line (a fraction bar on the rule, a two-row matrix with a row
  either side). It never runs into the writing above or below it. Inline math
  keeps its baseline on the rule and may reach slightly over the line.
- **Wide formulas** break where you would break them by hand. A box, a matrix,
  or anything in braces is never broken; if one of those is wider than the
  page you get a warning, and can split it yourself (for example a two-line
  `\boxed{\begin{array}{l} ... \\ ... \end{array}}`). Nothing is ever shrunk to
  fit.
- **Matrices of fractions** get a little extra space between rows, so one
  row's denominators do not touch the next row's numerators.
- **Natural variation.** Each word gets a small random tilt, offset and ink
  density, each line a slight drift, and each character a choice among your
  font variants, all drawn from the seed.
- `--analyze` prints the measured report (line density, equation breaks, page
  assignments, warnings, glyph fallbacks) and saves it beside the PDF. It is a
  geometry check, not a proofreader.

## The phone-photo look

`--photo`, on by default in the app, makes each page look like a phone photo of
the paper rather than a printout. Every page gets its own light and angle from
the seed.

```mermaid
flowchart LR
    page["Rendered page"] --> ink["Ink<br/>uneven pressure,<br/>slight bleed"]
    ink --> paper["Paper grain"]
    paper --> shape["Bend and tilt<br/>bulge, curl into the binding,<br/>phone not quite square"]
    shape --> light["Room light<br/>dimmer and warm, uneven,<br/>gutter shadow, dark corners"]
    light --> camera["Camera<br/>soft focus, sharpening,<br/>sensor noise"]
    camera --> jpeg["JPEG page<br/>in the PDF"]
```

The pages become images, like a scanner app's PDF, so the text is no longer
selectable. A 25-page document takes about 20 seconds more and comes to about
6 MB.

## Your own handwriting

```mermaid
flowchart LR
    have["A handwriting .ttf<br/>you already have"] --> add["App: Add .ttf font...<br/>CLI: --custom-font"]
    tpl["Print a template<br/>custom_font/template_gen.py"] --> write["Fill it in by hand,<br/>on paper or a tablet"]
    write --> extract["extract_glyphs.py<br/>cut out each character"]
    extract --> build["build_font.py<br/>trace them into a .ttf"]
    build --> add
    add --> hands["~/.handwriting/hands/<br/>variants A-D + hand.json"]
```

- **A font you have:** **Add .ttf font…** takes one to four `.ttf` files of one
  handwriting (files named `X-A.ttf`…`X-D.ttf` become those variants), checks
  each is a real font with letters, and copies them into
  `~/.handwriting/hands/`, where they stay in the style list. The size is set
  so their lowercase letters match the bundled styles; adjust `font_size` and
  `line_height` in that hand's `hand.json`.
- **Your own writing:** [custom_font/README.md](custom_font/README.md) walks
  through filling in templates (on paper or in GoodNotes) and turning them into
  fonts, including handwritten brackets, arrows and math symbols.
- **A hand directory** holds up to four variants and an optional `hand.json`:

  ```text
  ~/.handwriting/hands/my-hand/
      hand.json     {"display": "My handwriting", "font_size": 30, "line_height": 44}
      A.ttf  B.ttf  C.ttf  D.ttf
  ```

  Only `A` is required. Variants may be named `A.ttf` or `<Anything>-A.ttf`.
  `HANDWRITING_HANDS` adds another directory to search, and the original
  `custom_font/output/` location is still read. Your own hands are listed
  before the bundled ones, so one of yours is selected by default.

With `--hand-math`, letters and digits come from whichever variant actually
contains them; square brackets use centrelines traced from your samples and
keep a consistent pen weight as a matrix grows (`--bracket-stroke-scale`
adjusts it); vector arrows and radicals follow your samples too. Characters
your font lacks stay typeset and are listed in the `--analyze` report.
Personal fonts and samples are ignored by Git and never leave your computer.

## Development

```sh
python -m pip install -r requirements-dev.txt
python -m playwright install chromium
python -m unittest discover -s tests -v     # unit tests
python tests/browser_layout.py               # layout in real Chromium
python tests/browser_handwriting.py          # fonts, brackets, glyph selection
```

The browser suites build a synthetic handwriting when no personal fonts are
present, so they run on any machine and in CI. See
[CONTRIBUTING.md](CONTRIBUTING.md) for pull requests.

| File | Role |
|---|---|
| `app.py` | The Tkinter desktop app |
| `handwrite.py` | Command line, fonts, the HTML page, Chromium and PDF output |
| `clean.py` | Messy-paste repair, parsing prose and math, splitting equations |
| `layout.js` | Measured layout: wrapping formulas, placing them on the rules, filling pages |
| `handwriting.js` / `delimiters.js` | Handwritten glyphs, brackets, roots and arrows |
| `random.js` | The seeded random generator every layer shares |
| `photo_effect.py` | The phone-photo finish |
| `pdf_text.py` / `claude_reader.py` | Reading PDFs from their text layer / with the Anthropic API |
| `hands.py` | Which handwriting styles exist, and installing `.ttf` hands |
| `paper.py` | Finding the ruled lines on your own paper |
| `custom_font/` | Tools for building fonts from your handwriting samples |
| `fonts/`, `assets/katex/` | Bundled handwriting fonts and KaTeX (no network needed to render) |
| `docs/` | [Architecture](docs/ARCHITECTURE.md) and [roadmap](docs/ROADMAP.md) |

## Credits

This project is built on **[handwriting](https://github.com/Bigyan1313/handwriting)**
by **Bigyan Dhakal** ([Bigyan1313](https://github.com/Bigyan1313)), released under
the MIT license. The original project created the foundation everything here
stands on:

- the desktop app and the command-line renderer;
- handwritten math on top of KaTeX: glyph swapping, handwritten brackets,
  square roots and vector arrows, and pen weights calibrated from samples;
- the measured page layout in headless Chromium, and landing the writing on
  the ruled lines;
- the toolkit that turns handwriting samples into fonts with several variants;
- writing onto your own ruled paper, handwriting profiles, the test suites and
  the architecture notes.

This version adds:

- PDF input, transcribed with the Anthropic API or read from the text layer,
  with a warning when drawn math is lost;
- any handwriting `.ttf` as a style, straight from the app;
- wrapping of formulas too wide for the line, and a compact page layout;
- evenly drawn ruled lines, fractions and matrices placed on the rules without
  collisions, and room between rows of fractions in matrices;
- the phone-photo finish;
- Windows fixes (UTF-8 throughout).

It also relies on [KaTeX](https://katex.org/) for math layout,
[Google Fonts](https://fonts.google.com/) handwriting faces,
[Playwright](https://playwright.dev/python/) and Chromium,
[PyMuPDF](https://pymupdf.readthedocs.io/), [fontTools](https://github.com/fonttools/fonttools),
[Pillow](https://python-pillow.org/), [NumPy](https://numpy.org/) and the
[Anthropic Python SDK](https://github.com/anthropics/anthropic-sdk-python).
Their licenses are listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

## License

[MIT](LICENSE). You may use, modify and redistribute this project; keep the
copyright and license notice with copies. Bundled fonts and KaTeX keep their own
licenses ([THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)).
