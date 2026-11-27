"""Read the text out of a PDF so it can be rewritten in handwriting.

A PDF stores text as positioned lines, not paragraphs, and every line of the
renderer's input becomes its own paragraph. So the lines of each page are
joined back into paragraphs: a paragraph ends where a line stops well short of
the right margin, where the gap to the next line is larger than usual, or where
the next line starts a list item. End-of-line hyphenation is undone and page
numbers in the top and bottom margins are dropped. Pages are read top to bottom
as a single column.

Math comes out as the Unicode characters the PDF shows, not LaTeX; edit it in
the app before saving if it needs to be typeset. Only PDFs with real, selectable
text work. A scan or a photo of handwriting has no text to read, and is
reported as such. Free of GUI dependencies.
"""
import re
import statistics
from dataclasses import dataclass
from pathlib import Path

# A line that starts a list item: bullets, "1.", "(a)", "b)" and the like.
LIST_ITEM_RE = re.compile(r'^(?:[•◦▪‣·*\-–—]|\(?\d{1,3}[.)]|\(?[a-zA-Z][.)]|\([ivx]+\))\s')
PAGE_NUMBER_RE = re.compile(r'^(?:page\s+)?\d{1,4}(?:\s*(?:of|/)\s*\d{1,4})?$', re.IGNORECASE)
MARGIN = 0.08      # fraction of the page height treated as header/footer
SHORT_LINE = 0.15  # a line ending this far (of the column width) from the right margin ends a paragraph
WIDE_GAP = 0.8     # a gap above a line larger than this many line heights starts a paragraph


class PdfTextError(ValueError):
    """The PDF could not be read, or has no text in it."""


@dataclass
class Row:
    """One visual line of text on a page."""
    text: str
    left: float
    top: float
    right: float
    bottom: float

    @property
    def height(self):
        return self.bottom - self.top


class _Placed:
    """Characters already read on a page, to recognise a second copy of one."""

    def __init__(self):
        self.by_char = {}

    def seen(self, char, box):
        """True if this character was already read at this spot; else remember it."""
        x, y = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
        width, height = box[2] - box[0], box[3] - box[1]
        for other_x, other_y, other_height in self.by_char.get(char, ()):
            if (abs(x - other_x) <= max(1.5, 0.3 * width)
                    and abs(y - other_y) <= 0.35 * max(height, other_height)):
                return True
        self.by_char.setdefault(char, []).append((x, y, height))
        return False


def _rows(page, flags):
    """The page's text lines, with pieces that share a line merged left to right.

    Some PDFs (browser output with text effects, fake bold) store text twice,
    one copy laid over the other, and the two copies may break into lines
    differently. Two real characters never share a spot, so a character found
    where the same character was already read is a copy, and is dropped.
    """
    pieces, placed = [], _Placed()
    for block in page.get_text('rawdict', flags=flags, sort=True)['blocks']:
        for line in block.get('lines', []):
            chars = [char for span in line['spans'] for char in span['chars']
                     if char['c'].isspace() or not placed.seen(char['c'], char['bbox'])]
            text = re.sub(r'\s+', ' ', ''.join(char['c'] for char in chars)).strip()
            if not text:
                continue
            ink = [char['bbox'] for char in chars if not char['c'].isspace()]
            pieces.append(Row(text, min(b[0] for b in ink), min(b[1] for b in ink),
                              max(b[2] for b in ink), max(b[3] for b in ink)))
    rows = []
    for piece in pieces:
        last = rows[-1] if rows else None
        middle = (piece.top + piece.bottom) / 2
        if last and last.top <= middle <= last.bottom and piece.left >= last.right - 1:
            last.text += ' ' + piece.text
            last.right = max(last.right, piece.right)
            last.top, last.bottom = min(last.top, piece.top), max(last.bottom, piece.bottom)
        else:
            rows.append(piece)
    height = page.rect.height
    return [row for row in rows if not (
        (row.bottom < height * MARGIN or row.top > height * (1 - MARGIN))
        and PAGE_NUMBER_RE.match(row.text))]


def _paragraphs(rows):
    """Join a page's rows into paragraphs."""
    if not rows:
        return []
    column_left = min(row.left for row in rows)
    column_right = max(row.right for row in rows)
    width = max(column_right - column_left, 1)
    line_height = statistics.median(row.height for row in rows)
    paragraphs = [rows[0].text]
    for previous, row in zip(rows, rows[1:]):
        ends_short = previous.right < column_right - SHORT_LINE * width
        wide_gap = row.top - previous.bottom > WIDE_GAP * line_height
        if ends_short or wide_gap or LIST_ITEM_RE.match(row.text):
            paragraphs.append(row.text)
            continue
        current = paragraphs[-1]
        if len(current) > 1 and current.endswith('-') and current[-2].isalpha() \
                and row.text[:1].islower():
            paragraphs[-1] = current[:-1] + row.text
        else:
            paragraphs[-1] = current + ' ' + row.text
    return paragraphs


def extract_text(path):
    """Return the PDF's text: one paragraph per line, a blank line between each."""
    try:
        import pymupdf
    except ImportError as error:
        raise PdfTextError('Reading PDFs needs PyMuPDF. Install it with: '
                           'python -m pip install pymupdf') from error
    name = Path(path).name
    try:
        document = pymupdf.open(path)
    except Exception as error:  # PyMuPDF raises several unrelated types here
        raise PdfTextError(f'Could not open {name} as a PDF ({error}).') from error
    with document:
        if not document.is_pdf:
            raise PdfTextError(f'{name} is not a PDF.')
        if document.needs_pass:
            raise PdfTextError(f'{name} is password-protected. '
                               'Save an unprotected copy and open that instead.')
        flags = pymupdf.TEXT_MEDIABOX_CLIP  # ligatures expanded, e.g. "ﬁ" -> "fi"
        paragraphs = []
        for page in document:
            paragraphs.extend(_paragraphs(_rows(page, flags)))
    if not paragraphs:
        raise PdfTextError(f'{name} has no selectable text. It may be a scan or a '
                           'photo; only PDFs whose text you can select and copy '
                           'can be converted.')
    return '\n\n'.join(paragraphs) + '\n'
