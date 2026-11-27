import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pymupdf

import clean
import pdf_text

PARAGRAPH = ('The area of a circle grows with the square of its radius, so doubling '
             'the radius makes the area four times as large, which is easy to check.')


class PdfTextTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)

    def pdf(self, draw):
        path = Path(self.directory.name) / 'input.pdf'
        document = pymupdf.open()
        draw(document)
        document.save(path)
        document.close()
        return path

    def test_wrapped_lines_are_joined_into_one_paragraph(self):
        def draw(document):
            page = document.new_page()
            page.insert_textbox(pymupdf.Rect(72, 72, 260, 300), PARAGRAPH, fontsize=11)
        text = pdf_text.extract_text(self.pdf(draw))
        self.assertEqual(text, PARAGRAPH + '\n')

    def test_list_items_and_separate_paragraphs_keep_their_own_lines(self):
        def draw(document):
            page = document.new_page()
            page.insert_textbox(pymupdf.Rect(72, 72, 400, 120), 'Answer each part.', fontsize=11)
            page.insert_textbox(pymupdf.Rect(72, 140, 400, 220),
                                '1. Find the area.\n2. Find the radius.\n- Show your work.',
                                fontsize=11)
        paragraphs = pdf_text.extract_text(self.pdf(draw)).strip().split('\n\n')
        self.assertEqual(paragraphs, ['Answer each part.', '1. Find the area.',
                                      '2. Find the radius.', '- Show your work.'])

    def test_end_of_line_hyphenation_is_undone(self):
        def draw(document):
            page = document.new_page()
            page.insert_text((72, 80), 'a fairly long line of text that ends with a hyphen-', fontsize=11)
            page.insert_text((72, 94), 'ated word', fontsize=11)
        self.assertIn('hyphenated word', pdf_text.extract_text(self.pdf(draw)))

    def test_page_numbers_in_the_margin_are_dropped(self):
        def draw(document):
            for number in (1, 2):
                page = document.new_page()
                page.insert_text((72, 80), f'Page body {number}.', fontsize=11)
                page.insert_text((290, page.rect.height - 20), str(number), fontsize=10)
        self.assertEqual(pdf_text.extract_text(self.pdf(draw)),
                         'Page body 1.\n\nPage body 2.\n')

    def test_a_line_stored_twice_in_the_same_place_is_read_once(self):
        def draw(document):
            page = document.new_page()
            for offset in (0, 0.6):  # an invisible copy laid over the visible text
                page.insert_text((72 + offset, 80), 'State the theorem.', fontsize=11)
            page.insert_text((72, 200), 'State the theorem.', fontsize=11)  # a real repeat
        self.assertEqual(pdf_text.extract_text(self.pdf(draw)),
                         'State the theorem.\n\nState the theorem.\n')

    def test_unicode_survives(self):
        def draw(document):
            # The built-in PDF fonts cannot draw these characters; Kalam can.
            page = document.new_page()
            font = Path(__file__).resolve().parents[1] / 'fonts' / 'Kalam-Regular.ttf'
            page.insert_font(fontname='kalam', fontfile=str(font))
            page.insert_text((72, 80), 'Area — 3×r', fontsize=11, fontname='kalam')
        self.assertEqual(pdf_text.extract_text(self.pdf(draw)), 'Area — 3×r\n')

    def test_output_parses_as_one_paragraph_block_per_paragraph(self):
        def draw(document):
            page = document.new_page()
            page.insert_textbox(pymupdf.Rect(72, 72, 260, 300), PARAGRAPH, fontsize=11)
        blocks = clean.parse_blocks(pdf_text.extract_text(self.pdf(draw)))
        self.assertEqual(len(blocks), 1)
        self.assertEqual(blocks[0][0], 'para')

    def test_a_pdf_without_text_is_reported(self):
        def draw(document):
            page = document.new_page()
            page.draw_rect(pymupdf.Rect(72, 72, 200, 200), color=(0, 0, 0), fill=(0, 0, 0))
        with self.assertRaisesRegex(pdf_text.PdfTextError, 'no selectable text'):
            pdf_text.extract_text(self.pdf(draw))

    def test_a_file_that_is_not_a_pdf_is_reported(self):
        path = Path(self.directory.name) / 'notes.pdf'
        path.write_text('just text', encoding='utf-8')
        with self.assertRaises(pdf_text.PdfTextError):
            pdf_text.extract_text(path)


if __name__ == '__main__':
    unittest.main()
