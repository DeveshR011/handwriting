// Runs after fonts load, before final delimiter replacement and PDF printing.
const layoutRandom = mkRand(layoutConfig.seed + 104729);
const layoutReport = {pages: [], equations: [], lines: [], warnings: []};
function mathWidth(el) {
  const ink = el.querySelector('.katex-html');
  return ink ? Math.max(ink.getBoundingClientRect().width, ink.scrollWidth) : el.scrollWidth;
}
// Places an expression may be broken across lines, from most to least natural:
// after a quad space or a spaced list comma ("x = 1, \; y = 2"), before a
// relation or arrow, after any comma, before a plus. Never inside braces,
// environments or \left...\right pairs.
const LIST_SPACES = new Set(['\\;', '\\:', '\\,', '\\ ', '\\quad', '\\qquad']);
const MATH_BREAKS = [
  {after: new Set(['\\quad', '\\qquad']), lists: true},
  {before: new Set(['=', '<', '>', '\\Rightarrow', '\\Leftarrow', '\\Leftrightarrow', '\\implies',
    '\\iff', '\\to', '\\rightarrow', '\\xrightarrow', '\\xleftarrow', '\\neq', '\\ne', '\\leq', '\\geq', '\\le', '\\ge',
    '\\approx', '\\equiv', '\\mapsto'])},
  {after: new Set([','])},
  {before: new Set(['+'])},
];
function mathParts(tex, tier) {
  const {before = new Set(), after = new Set(), lists = false} = MATH_BREAKS[tier];
  const token = /\\(?:begin|end)\{[^}]+\}|\\(?:left|right)(?![A-Za-z])|\\[A-Za-z]+|\\.|[{}=<>,+]/g;
  let depth = 0, env = 0, delimiters = 0, previous = null;
  const cuts = [];
  for (const m of tex.matchAll(token)) {
    const t = m[0];
    if (depth === 0 && env === 0 && delimiters === 0) {
      const listBreak = lists && LIST_SPACES.has(t) && previous?.[0] === ','
        && !tex.slice(previous.index + 1, m.index).trim();
      if (before.has(t) && tex.slice(0, m.index).trim()) cuts.push(m.index);
      else if ((after.has(t) || listBreak) && tex.slice(m.index + t.length).trim()) cuts.push(m.index + t.length);
    }
    previous = m;
    if (t.startsWith('\\begin{')) env++;
    else if (t.startsWith('\\end{')) env--;
    else if (t === '\\left') delimiters++;
    else if (t === '\\right') delimiters--;
    else if (t === '{') depth++;
    else if (t === '}') depth--;
  }
  if (depth || env || delimiters) return [tex];
  const offsets = [0, ...cuts, tex.length];
  return offsets.slice(1).map((end, i) => tex.slice(offsets[i], end));
}
// Break a display expression into as few lines as possible that each pass
// fits(), trying the most natural break points first. A piece with no break
// point left is kept whole (and reported as overwide later).
function splitToFit(tex, fits, tier = 0) {
  if (tier >= MATH_BREAKS.length || fits(tex)) return [tex];
  const parts = mathParts(tex, tier);
  if (parts.length < 2) return splitToFit(tex, fits, tier + 1);
  const packed = [];
  let current = '';
  for (const part of parts) {
    if (current && !fits(current + part)) { packed.push(current); current = part; }
    else current += part;
  }
  packed.push(current);
  // A piece still too wide is broken at the next kind of break point together
  // with the line before it, so that line fills up instead of standing short
  // (no lone "v" above "= c_1 [...] + c_2 [...] + ...").
  const lines = [];
  for (const piece of packed) {
    if (fits(piece)) lines.push(piece);
    else lines.push(...splitToFit((lines.length ? lines.pop() : '') + piece, fits, tier + 1));
  }
  return lines;
}
// Cut a wide inline expression at every break point of the most natural kind
// that makes each piece fit; the line filler then packs the pieces like words.
function inlinePieces(tex, fits, tier = 0) {
  if (tier >= MATH_BREAKS.length || fits(tex)) return [tex];
  const parts = mathParts(tex, tier);
  if (parts.length < 2) return inlinePieces(tex, fits, tier + 1);
  return parts.flatMap(part => inlinePieces(part, fits, tier + 1));
}
// Rejoin neighbouring lines that fit together, so no short piece is left on a
// line of its own.
function joinPieces(pieces, fits) {
  const joined = [];
  for (const piece of pieces) {
    const last = joined.length - 1;
    if (last >= 0 && fits(joined[last] + ' ' + piece)) joined[last] += ' ' + piece;
    else joined.push(piece);
  }
  return joined;
}
// An inline expression is one unbreakable unit when lines are filled, so one
// wider than the column runs off the page. Cut it into pieces that fit; the
// line filler then wraps between them like words.
function splitWideInlineMath() {
  document.querySelectorAll('#source .math-src').forEach(el => {
    const para = el.closest('.para');
    if (!para) return;
    const available = para.clientWidth - 24;  // room for the line's random indent
    const original = el.dataset.tex;
    // Measure a handwritten copy on one line, as it will be drawn (written
    // lines never wrap; here KaTeX would wrap at relations and hide the width).
    const probe = document.createElement('span');
    probe.className = 'math-src';
    probe.style.whiteSpace = 'nowrap';
    el.after(probe);
    const fits = tex => {
      probe.dataset.tex = tex;
      katex.render(tex, probe, {displayMode: false, throwOnError: false});
      decorateMath(probe);
      return mathWidth(probe) <= available;
    };
    const pieces = inlinePieces(original, fits).map(tex => tex.trim()).filter(Boolean);
    probe.remove();
    if (pieces.length < 2) return;
    // Spaces between the pieces, so the line filler may break between them.
    el.replaceWith(...pieces.flatMap((tex, i) => {
      const piece = document.createElement('span');
      piece.className = 'math-src';
      piece.dataset.tex = tex;
      katex.render(tex, piece, {displayMode: false, throwOnError: false});
      return i ? [' ', piece] : [piece];
    }));
    layoutReport.equations.push({latex: original, inline: true, appliedLines: pieces.length});
  });
}
function prepareEquations() {
  document.querySelectorAll('.display-math-src').forEach(el => {
    const available = el.clientWidth - 32;
    const original = el.dataset.tex;
    function render(tex) {
      el.dataset.tex = tex;
      katex.render(tex, el, {displayMode: true, throwOnError: false});
      decorateMath(el);
    }
    // A chain of more than two matrices joined by arrows reads better broken.
    const longChain = tex => (tex.match(/\\begin\{(?:[bpBvV]?matrix|array)\}/g) || []).length > 2
      && /\\(?:xrightarrow|rightarrow|to)(?![a-z])/.test(tex);
    const fits = tex => { render(tex); return !longChain(tex) && mathWidth(el) <= available; };
    // Break a display too wide for the page (or a long chain) into lines: at
    // quad spaces and list commas first, then relations, commas, plus signs.
    const lines = joinPieces(splitToFit(original, fits).map(t => t.trim()).filter(Boolean), fits);
    for (const tex of lines) {
      const line = document.createElement('div');
      line.className = 'display-math-src';
      line.dataset.tex = tex;
      katex.render(tex, line, {displayMode: true, throwOnError: false});
      el.before(line);
      decorateMath(line);
    }
    el.remove();
    layoutReport.equations.push({latex: original, appliedLines: lines.length});
  });
}
// Ruled paper drawn as real lines. A CSS gradient repeating every line prints
// as a shading that PDF viewers draw unevenly (some rules vanish, others
// thicken); vector lines come out evenly spaced in every viewer. Rules sit
// half a pixel above each multiple of the line height, where
// first_rule_offset() puts the baselines.
function drawRules(page) {
  const ns = 'http://www.w3.org/2000/svg';
  const {pageWidth: width, pageHeight: height, lineHeight: LH, marginColumn} = layoutConfig;
  const svg = document.createElementNS(ns, 'svg');
  svg.classList.add('rules');
  svg.setAttribute('width', width); svg.setAttribute('height', height);
  svg.setAttribute('viewBox', `0 0 ${width} ${height}`);
  svg.setAttribute('aria-hidden', 'true');
  const rule = (x1, y1, x2, y2, color, stroke) => {
    const line = document.createElementNS(ns, 'line');
    Object.entries({x1, y1, x2, y2, stroke: color, 'stroke-width': stroke})
      .forEach(([name, value]) => line.setAttribute(name, value));
    svg.append(line);
  };
  for (let y = LH; y <= height; y += LH) rule(0, y - 0.5, width, y - 0.5, 'rgba(120, 150, 200, 0.55)', 1);
  rule(marginColumn + 1, 0, marginColumn + 1, height, 'rgba(214, 84, 84, 0.55)', 2);
  page.prepend(svg);
}
// Keep the writing on the ruled lines: everything takes whole lines, so every
// line of writing after a formula still sits on a rule. A formula in a line
// of writing keeps its baseline on the rule; a part of it reaching up to a
// third of a line past that line just overlaps the neighbouring line, as
// handwriting does, and a taller part gets whole extra lines.
function alignMathToRules() {
  const LH = layoutConfig.lineHeight, slack = 0.3 * LH;
  const source = document.getElementById('source');
  const probe = document.createElement('div');
  probe.className = 'hand-line';
  const marker = document.createElement('span');
  marker.style.cssText = 'display:inline-block;width:0;height:0;vertical-align:baseline;';
  probe.append(marker);
  source.append(probe);
  // Where an ordinary line of writing puts its baseline (the rule).
  const ascent = marker.getBoundingClientRect().top - probe.getBoundingClientRect().top;
  const descent = LH - ascent;
  const extraLines = overhang => overhang <= slack ? 0 : Math.ceil((overhang - slack) / LH);
  // Margins that cancel the overhang within the slack and round the rest up
  // to whole lines; the line holding the formula then stays a whole number
  // of lines tall with its baseline on a rule.
  const margins = (above, below) => [
    above > ascent ? ascent + extraLines(above - ascent) * LH - above : 0,
    below > descent ? descent + extraLines(below - descent) * LH - below : 0];
  source.querySelectorAll('.math-src').forEach(el => {
    const place = document.createComment('');
    el.replaceWith(place);
    probe.replaceChildren(marker, el);
    const box = el.getBoundingClientRect(), baseline = marker.getBoundingClientRect().top;
    place.replaceWith(el);
    const [top, bottom] = margins(baseline - box.top, box.bottom - baseline);
    el.style.marginTop = top + 'px';
    el.style.marginBottom = bottom + 'px';
  });
  probe.remove();
  // A displayed formula gets whole lines of its own and stays inside them (a
  // line of writing above or below fills its line nearly to the edge). On
  // its lines it is written as on ruled paper: its baseline on a rule or,
  // when that takes fewer lines, its middle on a rule - a fraction bar on the
  // rule, a two-row matrix with a row either side of it.
  const tolerance = 2, gap = 3;
  source.querySelectorAll('.display-math-src').forEach(el => {
    el.style.marginTop = el.style.marginBottom = '0px';
    delete el.dataset.overhang;
    const formula = el.querySelector('.katex-html');
    if (!formula) {  // not rendered: just round it up to whole lines
      el.style.marginBottom = (Math.max(1, Math.ceil(el.offsetHeight / LH)) * LH - el.offsetHeight) + 'px';
      return;
    }
    const mark = marker.cloneNode();
    formula.before(mark);  // on the formula's own line: its top is the baseline
    const box = formula.getBoundingClientRect(), baseline = mark.getBoundingClientRect().top;
    mark.remove();
    const above = baseline - box.top, below = box.bottom - baseline;
    const axis = 0.25 * parseFloat(getComputedStyle(formula).fontSize);  // KaTeX's math axis
    // A formula right below another starts clear of where that one ends.
    const previous = el.previousElementSibling;
    const taken = previous && previous.dataset.overhang !== undefined ? Number(previous.dataset.overhang) : -Infinity;
    const up = Math.min(tolerance, -taken - gap);
    // Baseline from the top of the formula's lines: on a rule, or the axis on a rule.
    const onRule = lift => {
      const k = Math.max(0, Math.ceil((above - lift - ascent - up) / LH));
      const base = ascent + k * LH + lift;
      return {base, lines: Math.max(k + 1, Math.ceil((base + below - tolerance) / LH))};
    };
    let best = [onRule(0), onRule(axis)].reduce((a, b) => b.lines < a.lines ? b : a);
    // Something lopsided (a sum with limits) may still fit fewer lines centred.
    const lines = Math.max(1, Math.ceil((above + below - up - tolerance) / LH));
    if (lines < best.lines) best = {lines, base: (lines * LH - above - below) / 2 + above};
    const shift = best.base - (baseline - el.getBoundingClientRect().top);
    el.style.marginTop = shift + 'px';
    el.style.marginBottom = (best.lines * LH - shift - el.offsetHeight) + 'px';
    // How far the formula reaches past the bottom of its last line
    // (negative: how much of that line it leaves free).
    el.dataset.overhang = String(best.base + below - best.lines * LH);
  });
}
function paginate() {
  const LH = layoutConfig.lineHeight;
  const source = document.getElementById('source');
  // Build actual lines from measured atomic words/math. Bound word count as well
  // as width so strings of short words cannot pack the whole writable column.
  source.querySelectorAll('.para').forEach((para, paragraphId) => {
    const atoms = [];
    // An atom written with no space before it (the "." after "$x$", the
    // ")" after "($n = 2$") is glued: no gap, and never the start of a line.
    let spaced = true;
    function add(atom, label) {
      if (label) atom.classList.add('label');
      if (atoms.length && !spaced) atom.dataset.glue = 'true';
      atoms.push(atom);
      spaced = false;
    }
    function collect(node, label = false) {
      if (node.nodeType === Node.TEXT_NODE) {
        for (const token of node.textContent.match(/\s+|\S+/g) || []) {
          if (/^\s/.test(token)) { spaced = true; continue; }
          const span = document.createElement('span');
          span.className = 'w'; span.textContent = token;
          add(span, label);
        }
      } else if (node.matches('.w, .math-src')) {
        add(node, label);
      } else Array.from(node.childNodes).forEach(child => collect(child, label || node.matches('.label')));
    }
    Array.from(para.childNodes).forEach(node => collect(node));
    const isHeading = !!para.querySelector('.label');
    para.replaceChildren();
    let line, words;
    function newLine() {
      line = document.createElement('div'); line.className = 'hand-line';
      const indent = layoutConfig.jitter ? layoutRandom() * 8 : 0;
      line.style.marginLeft = indent + 'px';
      line.style.wordSpacing = '0px';
      line.dataset.gap = (layoutConfig.jitter ? .22 + layoutRandom() * .16 : .3);
      para.append(line); words = 0;
    }
    function place(atom) {
      if (line.childNodes.length) {
        const gap = document.createElement('span');
        gap.textContent = ' '; gap.style.display = 'inline-block';
        gap.style.width = atom.dataset.glue === 'true' ? '0px' : line.dataset.gap + 'em';
        line.append(gap);
      }
      line.append(atom);
    }
    const wordCount = atom => atom.matches('.math-src') ? 0 : 1;
    newLine();
    for (const atom of atoms) {
      const count = wordCount(atom);
      place(atom);
      const width = atom.getBoundingClientRect().right - line.getBoundingClientRect().left;
      if (line.childNodes.length > 1 && (width > line.clientWidth - 8 || words + count > 11)) {
        // Move the atom to a new line, with the glued atoms before it, as
        // long as something stays behind on this line.
        let first = atom;
        while (first.dataset.glue === 'true' && first.previousSibling.previousSibling.previousSibling)
          first = first.previousSibling.previousSibling;
        const run = [];
        for (let node = first; node; node = node.nextSibling) run.push(node);
        first.previousSibling.remove();
        run.forEach(node => node.remove());
        const moved = run.filter((node, i) => i % 2 === 0);  // drop the gaps between them
        const carried = moved.slice(0, -1).reduce((n, a) => n + wordCount(a), 0);
        line.dataset.words = words - carried;
        newLine();
        moved.forEach(place);
        words = carried;
      }
      words += count;
      line.dataset.words = words;
    }
    if (isHeading) para.firstElementChild.dataset.heading = 'true';
    Array.from(para.children).forEach((line, index) => {
      line.dataset.paragraph = paragraphId;
      line.dataset.paragraphStart = index === 0 ? 'true' : 'false';
    });
    // Paragraphs become splittable at real line boundaries.
    para.replaceWith(...para.children);
  });
  let page, used, capacity, section, onlyHeadings, afterHeading = false;
  function newPage(minHeight = 0) {
    onlyHeadings = true;  // until something other than a heading is written
    page = document.createElement('div'); page.className = 'page';
    const bottom = parseFloat(getComputedStyle(source).paddingBottom);
    const choices = [1, 2].filter(n => layoutConfig.pageHeight - layoutConfig.baseTop - n * LH - bottom >= minHeight);
    const allowed = choices.length ? choices : [1, 2];
    const blank = allowed[Math.floor(layoutRandom() * allowed.length)];
    const top = layoutConfig.baseTop + blank * LH;
    page.style.paddingTop = top + 'px';
    if (layoutConfig.rules) drawRules(page);
    document.body.append(page);
    capacity = layoutConfig.pageHeight - top - parseFloat(getComputedStyle(page).paddingBottom);
    if (capacity < LH * 4) throw new Error('Paper/font settings leave fewer than four writable lines');
    used = 0; section = null;
    layoutReport.pages.push({page: layoutReport.pages.length + 1, blankTopLines: blank, problems: [], usedHeight: 0, capacity});
  }
  function height(el) {
    const s = getComputedStyle(el);
    return el.offsetHeight + (parseFloat(s.marginTop) || 0) + (parseFloat(s.marginBottom) || 0);
  }
  const groups = Array.from(source.children);
  const groupHeight = (group, count = Infinity) =>
    Array.from(group.children).slice(0, count).reduce((n, el) => n + height(el), 0);
  groups.forEach((group, index) => {
    const units = Array.from(group.children);
    if (!page) newPage();
    const firstChunk = units.slice(0, 2).reduce((n, el) => n + height(el), 0);
    const heading = group.dataset.keepWithNext === 'true';
    // Questions follow one another down the page, one blank ruled line apart
    // (none at the top of a page or after a heading), and continue onto the
    // next page at line or equation boundaries.
    const gap = () => used && !onlyHeadings && !afterHeading ? LH : 0;
    // A heading on its own (a title, "Part B") goes where what follows it can
    // start, rather than alone at the foot of a page.
    if (heading && used && !onlyHeadings) {
      let j = index, headings = 0;
      for (; groups[j]?.dataset.keepWithNext === 'true'; j++) headings += groupHeight(groups[j]);
      const rest = groups[j] ? Math.max(4 * LH, groupHeight(groups[j], 2)) : 0;
      if (gap() + headings + rest > capacity - used) newPage();
    }
    // Never start a question in the last four ruled lines. What follows
    // headings at the top of a page starts right under them.
    if (!heading && used && !onlyHeadings && capacity - used - gap() < Math.max(4 * LH, firstChunk)) newPage();
    let spacing = gap();
    used += spacing;
    afterHeading = heading;
    section = null;
    for (let i = 0; i < units.length; i++) {
      const el = units[i];
      const h = height(el);
      const next = units[i + 1];
      const keepNext = next && el.classList.contains('hand-line') && next.classList.contains('display-math-src');
      let required = h + (keepNext ? height(next) : 0);
      if (el.dataset.paragraph !== undefined) {
        const rest = [];
        for (let j = i; j < units.length && units[j].dataset.paragraph === el.dataset.paragraph; j++) rest.push(units[j]);
        const paragraphHeight = rest.reduce((n, unit) => n + height(unit), 0);
        // Keep short paragraphs whole; longer ones keep at least two lines
        // together at each break so a last clause never gets its own page.
        if (el.dataset.paragraphStart === 'true' && paragraphHeight <= 6 * LH) required = Math.max(required, paragraphHeight);
        else if (rest.length === 2 || el.dataset.paragraphStart === 'true') required = Math.max(required, h + (rest[1] ? height(rest[1]) : 0));
      }
      if (used && used + required > capacity) {
        newPage(); section = null; spacing = 0;
      }
      if (!section) {
        section = document.createElement('div'); section.className = 'problem-block';
        section.dataset.problem = group.dataset.problem; page.append(section);
        if (spacing) section.style.marginTop = spacing + 'px';
        spacing = 0;
        layoutReport.pages.at(-1).problems.push(group.dataset.problem);
      }
      section.append(el); used += h;
      if (!heading) onlyHeadings = false;
      if (h > capacity) layoutReport.warnings.push('Problem ' + group.dataset.problem + ': indivisible block exceeds page height; split this expression manually.');
      layoutReport.pages.at(-1).usedHeight = used;
    }
  });
  source.remove();
  document.querySelectorAll('.page .hand-line').forEach(line => {
    const words = Number(line.dataset.words);
    const p = line.closest('.page');
    const pageNumber = Array.from(document.querySelectorAll('.page')).indexOf(p) + 1;
    layoutReport.lines.push({page: pageNumber, words, heading: line.dataset.heading === 'true', top: line.getBoundingClientRect().top - p.getBoundingClientRect().top});
    if (layoutConfig.jitter) line.style.transform = `translateY(${(layoutRandom() - .5) * 3}px) rotate(${(layoutRandom() - .5) * .7}deg)`;
  });
  document.querySelectorAll('.page .math-src, .page .display-math-src').forEach(el => {
    const available = el.classList.contains('math-src') ? el.closest('.hand-line').clientWidth - 8 : el.clientWidth - 8;
    const width = mathWidth(el);
    if (width > available + 1) layoutReport.warnings.push(`Overwide equation (${Math.round(width)}px / ${Math.round(available)}px): ${el.dataset.tex}. Split its prose or expression manually.`);
  });
  document.querySelectorAll('.katex-error').forEach(el => layoutReport.warnings.push('Invalid LaTeX: ' + el.textContent));
  layoutReport.pageCount = layoutReport.pages.length;
  layoutReport.averageWordsPerLine = layoutReport.lines.length ? +(layoutReport.lines.reduce((n, l) => n + l.words, 0) / layoutReport.lines.length).toFixed(1) : 0;
  window.__layoutReport = layoutReport;
}
