import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import hands


@contextmanager
def isolated_hands(user=None, legacy=None, extra=None):
    """Pin every search root, so discovery never depends on the real machine."""
    with tempfile.TemporaryDirectory() as empty:
        environment = dict(os.environ)
        environment.pop('HANDWRITING_HANDS', None)
        if extra:
            environment['HANDWRITING_HANDS'] = str(extra)
        with patch.object(hands, 'USER_HANDS_DIR', Path(user or empty)), \
             patch.object(hands, 'LEGACY_FONT_DIR', Path(legacy or empty)), \
             patch.dict('os.environ', environment, clear=True):
            yield


def make_hand(root, name, variants='A', metadata=None):
    directory = root / name
    directory.mkdir(parents=True, exist_ok=True)
    for letter in variants:
        (directory / f'{letter}.ttf').touch()
    if metadata is not None:
        (directory / 'hand.json').write_text(json.dumps(metadata), encoding='utf-8')
    return directory


class StockHandTests(unittest.TestCase):
    def test_public_checkout_offers_only_the_bundled_fonts(self):
        with isolated_hands():
            self.assertEqual(hands.available_styles(), hands.FONTS)
            self.assertEqual([h.name for h in hands.available_hands()], list(hands.FONTS))

    def test_stock_hands_render_with_the_font_flag(self):
        with isolated_hands():
            self.assertEqual(hands.find_hand('kalam').options, ('--font', 'kalam'))
            self.assertFalse(hands.find_hand('kalam').personal)


class PersonalHandTests(unittest.TestCase):
    def test_personal_hands_come_first_so_one_is_the_default(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            make_hand(root, 'my-hand', 'AB')
            with isolated_hands(user=root):
                self.assertEqual(hands.available_styles()[0], 'my-hand')
                self.assertTrue(hands.find_hand('my-hand').personal)

    def test_missing_variants_are_omitted(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            make_hand(root, 'my-hand', 'ACD')
            with isolated_hands(user=root):
                options = hands.find_hand('my-hand').options
                self.assertIn('--custom-font-c', options)
                self.assertIn('--custom-font-d', options)
                self.assertNotIn('--custom-font-b', options)

    def test_hand_json_sets_display_name_and_metrics(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            make_hand(root, 'neat', 'A',
                      {'display': 'My neat hand', 'font_size': 26, 'line_height': 38})
            with isolated_hands(user=root):
                hand = hands.find_hand('My neat hand')
                self.assertIsNotNone(hand)
                self.assertEqual(hand.name, 'neat')
                self.assertEqual(hand.options[3], '26')
                self.assertEqual(hand.options[5], '38')

    def test_several_hands_are_all_offered(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ('first', 'second', 'third'):
                make_hand(root, name, 'AB')
            with isolated_hands(user=root):
                styles = hands.available_styles()
                self.assertEqual(styles[:3], ('first', 'second', 'third'))
                self.assertEqual(styles[3:], hands.FONTS)

    def test_a_directory_without_a_font_is_not_a_hand(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'empty').mkdir()
            with isolated_hands(user=root):
                self.assertEqual(hands.available_styles(), hands.FONTS)

    def test_env_var_hands_are_found_before_the_user_directory(self):
        with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
            make_hand(Path(a), 'from-env', 'A')
            make_hand(Path(b), 'from-home', 'A')
            with isolated_hands(user=Path(b), extra=Path(a)):
                self.assertEqual(hands.available_styles()[:2], ('from-env', 'from-home'))


class LegacyLayoutTests(unittest.TestCase):
    def test_original_bigyan_layout_still_works(self):
        with tempfile.TemporaryDirectory() as directory:
            legacy = Path(directory)
            for variant in 'ACD':
                (legacy / f'BigyanHand-{variant}.ttf').touch()
            with isolated_hands(legacy=legacy):
                self.assertEqual(hands.available_styles()[0], hands.PERSONAL_STYLE)
                options = hands.personal_font_options()
                self.assertEqual(options[1], str(legacy / 'BigyanHand-A.ttf'))
                self.assertNotIn('--custom-font-b', options)
                self.assertIn('--custom-font-c', options)

    def test_single_unsuffixed_font_is_treated_as_variant_a(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'BigyanHand.ttf'
            path.touch()
            self.assertEqual(hands.personal_font_options(directory)[1], str(path))

    def test_variant_a_wins_over_the_unsuffixed_font(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'BigyanHand.ttf').touch()
            (root / 'BigyanHand-A.ttf').touch()
            self.assertEqual(hands.personal_font_options(root)[1],
                             str(root / 'BigyanHand-A.ttf'))

    def test_a_directory_with_no_font_raises(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(FileNotFoundError):
                hands.personal_font_options(directory)


FONTS_DIR = Path(__file__).resolve().parents[1] / 'fonts'


class InstallHandTests(unittest.TestCase):
    """Adding a hand from .ttf files picked in the app."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.picked = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        self.addCleanup(shutil.rmtree, self.picked, True)

    def pick(self, name, source='Caveat-Variable.ttf'):
        path = self.picked / name
        path.write_bytes((FONTS_DIR / source).read_bytes())
        return path

    def test_a_single_font_becomes_a_selectable_hand(self):
        hand = hands.install_hand([self.pick('Neat Hand.ttf')], root=self.root)
        self.assertEqual(hand.display, 'Neat Hand')
        self.assertTrue((self.root / 'Neat Hand' / 'A.ttf').is_file())
        with isolated_hands(user=self.root):
            self.assertEqual(hands.available_styles()[0], 'Neat Hand')
            self.assertEqual(hands.find_hand('Neat Hand').options[1],
                             str(self.root / 'Neat Hand' / 'A.ttf'))

    def test_font_size_matches_the_stock_letter_height(self):
        # Caveat's x is ~0.35 em against Kalam's ~0.50, so it is drawn larger.
        size, line_height = hands.suggest_metrics(FONTS_DIR / 'Caveat-Variable.ttf')
        self.assertEqual(size, 31)
        self.assertGreaterEqual(line_height, size * 1.4)
        self.assertEqual(hands.suggest_metrics(FONTS_DIR / 'Kalam-Regular.ttf')[0], 22)

    def test_variant_suffixes_are_kept_and_the_rest_fill_in_order(self):
        picked = [self.pick('Mine-B.ttf'), self.pick('Mine-A.ttf'), self.pick('extra.ttf')]
        hand = hands.install_hand(picked, root=self.root)
        self.assertEqual(hand.display, 'Mine')
        options = hand.options
        self.assertIn('--custom-font-b', options)
        self.assertIn('--custom-font-c', options)
        self.assertNotIn('--custom-font-d', options)
        self.assertEqual((self.root / 'Mine' / 'B.ttf').read_bytes(), picked[0].read_bytes())

    def test_a_handwriting_profile_travels_with_its_font(self):
        font = self.pick('Mine-A.ttf')
        font.with_suffix('.handwriting.json').write_text('{}', encoding='utf-8')
        hands.install_hand([font], root=self.root)
        self.assertTrue((self.root / 'Mine' / 'A.handwriting.json').is_file())

    def test_adding_the_same_files_again_updates_rather_than_duplicates(self):
        font = self.pick('Mine.ttf')
        hands.install_hand([font], root=self.root)
        hands.install_hand([font], root=self.root)
        self.assertEqual([p.name for p in self.root.iterdir()], ['Mine'])

    def test_a_different_font_with_the_same_name_never_overwrites(self):
        existing = make_hand(self.root, 'Mine', 'A')
        hand = hands.install_hand([self.pick('Mine.ttf')], root=self.root)
        self.assertEqual(hand.display, 'Mine 2')
        self.assertEqual((existing / 'A.ttf').read_bytes(), b'')

    def test_a_stock_font_name_is_not_shadowed(self):
        hand = hands.install_hand([self.pick('kalam.ttf', 'Kalam-Regular.ttf')], root=self.root)
        self.assertEqual(hand.display, 'kalam (custom)')

    def test_bad_files_are_rejected_before_anything_is_copied(self):
        broken = self.picked / 'broken.ttf'
        broken.write_text('not a font', encoding='utf-8')
        for files, message in [([broken], 'not a readable'),
                               ([self.picked / 'notes.otf'], 'not a .ttf'),
                               ([self.pick(f'{n}.ttf') for n in 'abcde'], 'one to four'),
                               ([], 'one to four')]:
            with self.subTest(message), self.assertRaisesRegex(ValueError, message):
                hands.install_hand(files, root=self.root)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_a_font_without_letters_is_rejected(self):
        from fontTools.fontBuilder import FontBuilder
        from fontTools.pens.ttGlyphPen import TTGlyphPen
        builder = FontBuilder(1000, isTTF=True)
        builder.setupGlyphOrder(['.notdef', 'one'])
        builder.setupCharacterMap({ord('1'): 'one'})
        empty = TTGlyphPen(None).glyph()
        builder.setupGlyf({'.notdef': empty, 'one': empty})
        builder.setupHorizontalMetrics({'.notdef': (500, 0), 'one': (500, 0)})
        builder.setupHorizontalHeader(ascent=800, descent=-200)
        builder.setupNameTable({'familyName': 'Digits', 'styleName': 'Regular'})
        builder.setupOS2()
        builder.setupPost()
        path = self.picked / 'digits.ttf'
        builder.save(str(path))
        with self.assertRaisesRegex(ValueError, 'only 0 of the 26'):
            hands.install_hand([path], root=self.root)


class HeadlessTests(unittest.TestCase):
    def test_imports_without_pulling_in_a_gui_toolkit(self):
        """The point of this module: no Tk anywhere in its import graph, so the
        style logic still works on a headless machine."""
        result = subprocess.run(
            [sys.executable, '-c', "import sys, hands; assert 'tkinter' not in sys.modules"],
            cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == '__main__':
    unittest.main()
