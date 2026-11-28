import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
import pymupdf
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import photo_effect


def ruled_page(path, pages=2):
    doc = pymupdf.open()
    for number in range(pages):
        page = doc.new_page(width=612, height=792)
        page.draw_rect(page.rect, color=None, fill=(0.98, 0.97, 0.95))
        for y in range(60, 792, 30):
            page.draw_line((0, y), (612, y), color=(0.6, 0.7, 0.85), width=0.7)
        page.insert_text((80, 100), f'Page {number + 1}: x = 2', fontsize=20, color=(0.1, 0.15, 0.4))
    doc.save(path)


class PhotoEffectTests(unittest.TestCase):
    def test_pages_become_darker_photos(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'clean.pdf'
            ruled_page(source)
            output = Path(directory) / 'photo.pdf'
            photo_effect.photograph_pdf(source, output, seed=4, dpi=60)
            with pymupdf.open(source) as clean, pymupdf.open(output) as photo:
                self.assertEqual(photo.page_count, clean.page_count)
                for before, after in zip(clean, photo):
                    self.assertEqual(after.rect, before.rect)
                    self.assertEqual(after.get_text().strip(), '')  # a photo has no text layer
                    self.assertEqual(len(after.get_images()), 1)
                    shade = lambda page: np.frombuffer(page.get_pixmap(dpi=40).samples, np.uint8).mean()
                    self.assertLess(shade(after), shade(before) - 15)

    def test_same_seed_same_photo(self):
        page = Image.new('RGB', (300, 400), (250, 248, 240))
        page.paste((30, 40, 90), (50, 100, 250, 104))
        first = np.asarray(photo_effect.photograph(page, 7))
        self.assertTrue(np.array_equal(first, np.asarray(photo_effect.photograph(page, 7))))
        self.assertFalse(np.array_equal(first, np.asarray(photo_effect.photograph(page, 8))))
        self.assertEqual(first.shape, (400, 300, 3))

    def test_output_may_replace_source(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'notes.pdf'
            ruled_page(path, pages=1)
            photo_effect.photograph_pdf(path, path, dpi=50)
            with pymupdf.open(path) as photo:
                self.assertEqual(photo.page_count, 1)
                self.assertEqual(photo[0].get_text().strip(), '')
            self.assertEqual([p.name for p in Path(directory).iterdir()], ['notes.pdf'])


if __name__ == '__main__':
    unittest.main()
