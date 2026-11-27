"""Which handwriting styles are available to render with.

A *hand* is either one of the bundled fonts in ``fonts/``, or a directory of
your own traced handwriting. Personal hands are looked for in, in order:

    $HANDWRITING_HANDS          an extra directory of hands, for testing or a
                                shared drive
    ~/.handwriting/hands/       where your own hands normally live
    custom_font/output/         the original single-hand location, still read

A hand directory holds up to four ``.ttf`` variants and an optional
``hand.json``::

    my-hand/
        hand.json     {"display": "My handwriting", "font_size": 30,
                       "line_height": 44}
        A.ttf B.ttf C.ttf D.ttf

Variants may be named ``A.ttf`` or ``<Anything>-A.ttf``; a single unsuffixed
font is taken as variant A. ``install_hand`` makes such a directory from
``.ttf`` files you already have. Everything here is deliberately free of GUI
dependencies, so the style logic stays importable on a headless machine.
"""
import json
import os
import re
import shutil
from dataclasses import dataclass
from pathlib import Path

HERE = Path(__file__).resolve().parent
FONTS = ('kalam', 'indieflower', 'patrickhand', 'caveat', 'reeniebeanie',
         'shadowsintolight', 'gochihand')
VARIANTS = 'ABCD'

USER_HANDS_DIR = Path.home() / '.handwriting' / 'hands'
LEGACY_FONT_DIR = HERE / 'custom_font' / 'output'
PERSONAL_STYLE = 'My handwriting (Bigyan)'

# A hand built from handwriting usually has a smaller x-height than the stock
# fonts, so it needs a larger size to sit right on the same ruled lines.
DEFAULT_FONT_SIZE = 30
DEFAULT_LINE_HEIGHT = 44


@dataclass(frozen=True)
class Hand:
    """One selectable handwriting style, and the flags handwrite.py needs."""
    name: str          # stable identifier, e.g. 'kalam' or a directory name
    display: str       # what a person picks from a list
    options: tuple     # command-line options for handwrite.py

    @property
    def personal(self):
        return '--custom-font' in self.options


def _variant_paths(directory):
    """Map variant letter to font file, accepting 'A.ttf' and '<Name>-A.ttf'.

    A lone font with no variant suffix counts as A, so the original single-file
    layout keeps working.
    """
    found = {}
    for path in sorted(directory.glob('*.ttf')):
        stem = path.stem
        if len(stem) >= 2 and stem[-2] == '-' and stem[-1].upper() in VARIANTS:
            found.setdefault(stem[-1].upper(), path)
        elif len(stem) == 1 and stem.upper() in VARIANTS:
            found.setdefault(stem.upper(), path)
        else:
            found.setdefault('A', path)
    return found


def _read_metadata(directory):
    path = directory / 'hand.json'
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def hand_from_directory(directory):
    """Build a Hand from a directory, or None if it holds no usable font."""
    directory = Path(directory)
    variants = _variant_paths(directory)
    if 'A' not in variants:
        return None
    meta = _read_metadata(directory)
    legacy = directory.resolve() == LEGACY_FONT_DIR.resolve()
    default_display = PERSONAL_STYLE if legacy else directory.name
    options = ['--custom-font', str(variants['A']),
               '--font-size', str(meta.get('font_size', DEFAULT_FONT_SIZE)),
               '--line-height', str(meta.get('line_height', DEFAULT_LINE_HEIGHT))]
    for letter in 'BCD':
        if letter in variants:
            options.extend([f'--custom-font-{letter.lower()}', str(variants[letter])])
    return Hand(name=directory.name,
                display=str(meta.get('display', default_display)),
                options=tuple(options))


def hand_directories():
    """Every directory that might hold a personal hand, in preference order."""
    directories = []
    roots = []
    extra = os.environ.get('HANDWRITING_HANDS')
    if extra:
        roots.append(Path(extra))
    roots.append(USER_HANDS_DIR)
    for root in roots:
        if root.is_dir():
            directories.extend(sorted(p for p in root.iterdir() if p.is_dir()))
    if LEGACY_FONT_DIR.is_dir():
        directories.append(LEGACY_FONT_DIR)
    return directories


def personal_hands():
    """Your own hands, nearest search root first."""
    found, seen = [], set()
    for directory in hand_directories():
        hand = hand_from_directory(directory)
        if hand and hand.display not in seen:
            seen.add(hand.display)
            found.append(hand)
    return found


def stock_hands():
    """The handwriting fonts bundled in fonts/."""
    return [Hand(name=name, display=name, options=('--font', name)) for name in FONTS]


def available_hands():
    """Personal hands first, so one is picked by default when you have one."""
    return personal_hands() + stock_hands()


def find_hand(key):
    """Look a hand up by display name or identifier. None if there is no match."""
    for hand in available_hands():
        if key in (hand.display, hand.name):
            return hand
    return None


# --- adding a hand from font files you already have --------------------------

# Every stock font is drawn at 22px, where Kalam's lowercase x is this tall.
REFERENCE_SIZE = 22
REFERENCE_FONT = HERE / 'fonts' / 'Kalam-Regular.ttf'
MIN_LETTERS = 20  # of the 26 lowercase letters, for a font to be usable


def _x_height(font):
    """Height of the lowercase x as a fraction of the em, or None without one."""
    from fontTools.pens.boundsPen import BoundsPen
    glyph = font.getBestCmap().get(ord('x'))
    if glyph is None:
        return None
    glyphs = font.getGlyphSet()
    pen = BoundsPen(glyphs)
    glyphs[glyph].draw(pen)
    if pen.bounds is None:
        return None
    return (pen.bounds[3] - pen.bounds[1]) / font['head'].unitsPerEm


def check_font(path):
    """Open a font file, or raise ValueError saying why it can't write text."""
    from fontTools.ttLib import TTFont
    path = Path(path)
    if path.suffix.lower() != '.ttf':
        raise ValueError(f'{path.name} is not a .ttf font file.')
    try:
        font = TTFont(path)
        cmap = font.getBestCmap()
    except Exception as error:  # a damaged font can fail anywhere in fontTools
        raise ValueError(f'{path.name} is not a readable TrueType font ({error}).') from error
    letters = sum(1 for letter in 'abcdefghijklmnopqrstuvwxyz' if ord(letter) in (cmap or {}))
    if letters < MIN_LETTERS:
        raise ValueError(f'{path.name} has only {letters} of the 26 lowercase letters, '
                         'too few to write with.')
    return font


def suggest_metrics(path):
    """Font size and rule spacing that give this font Kalam's letter height."""
    from fontTools.ttLib import TTFont
    ratio = _x_height(check_font(path))
    reference = _x_height(TTFont(REFERENCE_FONT))
    if not ratio or not reference:
        return DEFAULT_FONT_SIZE, DEFAULT_LINE_HEIGHT
    size = max(16, min(44, round(REFERENCE_SIZE * reference / ratio)))
    return size, max(40, round(size * 1.45))


def _assign_variants(paths):
    """Map each chosen file to a variant letter: its own -A..-D suffix, else in order."""
    letters, rest = {}, []
    for path in paths:
        stem = path.stem
        suffix = stem[-1].upper() if len(stem) >= 2 and stem[-2] == '-' else None
        if suffix and suffix in VARIANTS and suffix not in letters:
            letters[suffix] = path
        else:
            rest.append(path)
    for path in rest:
        letters[next(letter for letter in VARIANTS if letter not in letters)] = path
    return dict(sorted(letters.items()))


def _hand_name(path):
    stem = path.stem
    if len(stem) >= 2 and stem[-2] == '-' and stem[-1].upper() in VARIANTS:
        stem = stem[:-2]
    name = re.sub(r'[^\w\- ]+', '', stem).strip() or 'My handwriting'
    return f'{name} (custom)' if name.lower() in FONTS else name


def install_hand(font_paths, root=None):
    """Copy one to four .ttf files of one handwriting into a hand directory.

    The hand is then offered like any other personal hand, now and on later
    runs. Each file is checked first, so nothing is copied from a bad set. A
    file named ``X-B.ttf`` becomes variant B; the rest fill A, B, C, D in
    order. A ``.handwriting.json`` profile beside a font is copied with it.
    Choosing the same files again updates that hand rather than adding another.
    """
    paths = [Path(p).resolve() for p in font_paths]
    if not 1 <= len(paths) <= len(VARIANTS):
        raise ValueError('Choose one to four .ttf files of the same handwriting.')
    for path in paths:
        check_font(path)
    variants = _assign_variants(paths)
    sources = sorted(str(path) for path in paths)
    root = Path(root) if root is not None else USER_HANDS_DIR
    name = _hand_name(variants['A'])
    directory, number = root / name, 1
    while directory.exists() and _read_metadata(directory).get('sources') != sources:
        number += 1
        directory = root / f'{name} {number}'
    display = directory.name
    directory.mkdir(parents=True, exist_ok=True)
    for old in [*directory.glob('*.ttf'), *directory.glob('*.handwriting.json')]:
        old.unlink()
    for letter, source in variants.items():
        target = directory / f'{letter}.ttf'
        shutil.copyfile(source, target)
        profile = source.with_suffix('.handwriting.json')
        if profile.is_file():
            shutil.copyfile(profile, target.with_suffix('.handwriting.json'))
    font_size, line_height = suggest_metrics(directory / 'A.ttf')
    (directory / 'hand.json').write_text(json.dumps({
        'display': display, 'font_size': font_size, 'line_height': line_height,
        'sources': sources}, indent=2) + '\n', encoding='utf-8')
    return hand_from_directory(directory)


# --- compatibility with the original two-function interface -----------------

def available_styles():
    return tuple(hand.display for hand in available_hands())


def personal_font_options(directory=None):
    """Options for the hand in ``directory`` (the legacy location by default)."""
    directory = Path(directory) if directory is not None else LEGACY_FONT_DIR
    hand = hand_from_directory(directory)
    if hand is None:
        raise FileNotFoundError(
            f'No handwriting font found in {directory}. Add a font named A.ttf '
            '(or BigyanHand-A.ttf) there and restart the app.')
    return list(hand.options)
