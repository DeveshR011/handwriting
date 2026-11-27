"""claude_reader against a stand-in client: no network, no API key, no cost."""
import base64
import re
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import anthropic
import httpx2
import pymupdf

import claude_reader


def reply(text, stop_reason='end_turn', input_tokens=1000, output_tokens=200):
    return SimpleNamespace(
        content=[SimpleNamespace(type='thinking', thinking=''),
                 SimpleNamespace(type='text', text=text)],
        stop_reason=stop_reason,
        usage=SimpleNamespace(input_tokens=input_tokens, output_tokens=output_tokens))


class FakeStream:
    def __init__(self, message):
        self.message = message

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def get_final_message(self):
        return self.message


class FakeMessages:
    """Answers each page from ``answers[page_number]``: a reply, or an exception."""

    def __init__(self, answers, delays=None):
        self.answers, self.delays = answers, delays or {}
        self.calls, self.lock = [], threading.Lock()

    def stream(self, **request):
        with self.lock:
            self.calls.append(request)
        prompt = request['messages'][0]['content'][1]['text']
        page = int(re.search(r'page (\d+) of', prompt).group(1))
        time.sleep(self.delays.get(page, 0))
        answer = self.answers[page]
        if isinstance(answer, Exception):
            raise answer
        return FakeStream(answer)


def fake_client(answers, delays=None):
    return SimpleNamespace(beta=SimpleNamespace(messages=FakeMessages(answers, delays)))


def api_error(cls, status):
    request = httpx2.Request('POST', 'https://api.anthropic.com/v1/messages')
    return cls('error', response=httpx2.Response(status, request=request), body=None)


class ClaudeReaderTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.pdf = self.directory / 'solutions.pdf'
        document = pymupdf.open()
        for number in (1, 2, 3):
            document.new_page(width=595, height=842).insert_text((72, 80), f'Page {number}')
        document.save(self.pdf)
        document.close()

    def test_pages_are_joined_in_page_order_whatever_order_they_finish(self):
        client = fake_client({1: reply('Q1. first'), 2: reply('second'), 3: reply('third')},
                             delays={1: 0.3, 2: 0.1})
        text, usage = claude_reader.transcribe_pdf(self.pdf, client=client)
        self.assertEqual(text, 'Q1. first\n\nsecond\n\nthird\n')
        self.assertEqual((usage.input_tokens, usage.output_tokens), (3000, 600))
        self.assertAlmostEqual(usage.cost, (3000 * 4 + 600 * 20) / 1e6)

    def test_each_request_sends_one_page_image_to_opus_with_fallback(self):
        client = fake_client({n: reply('x') for n in (1, 2, 3)})
        claude_reader.transcribe_pdf(self.pdf, client=client)
        calls = client.beta.messages.calls
        self.assertEqual(len(calls), 3)
        for call in calls:
            self.assertEqual(call['model'], 'claude-opus-5-5')
            self.assertEqual(call['fallbacks'], 'default')
            self.assertIn(claude_reader.FALLBACK_BETA, call['betas'])
            self.assertEqual(call['system'], claude_reader.SYSTEM_PROMPT)
            image = call['messages'][0]['content'][0]
            self.assertEqual(image['source']['media_type'], 'image/png')
            png = base64.b64decode(image['source']['data'])
            self.assertTrue(png.startswith(b'\x89PNG'))
        prompts = sorted(c['messages'][0]['content'][1]['text'] for c in calls)
        self.assertEqual(prompts, [f'Transcribe page {n} of 3.' for n in (1, 2, 3)])

    def test_page_images_are_large_enough_for_subscripts(self):
        pages = claude_reader.render_pages(self.pdf)
        pixmap = pymupdf.Pixmap(pages[0])
        self.assertEqual(max(pixmap.width, pixmap.height), claude_reader.LONG_EDGE_PX)

    def test_progress_is_reported_per_page(self):
        seen = []
        client = fake_client({n: reply('x') for n in (1, 2, 3)})
        claude_reader.transcribe_pdf(self.pdf, client=client,
                                     progress=lambda done, total: seen.append((done, total)))
        self.assertEqual(seen, [(0, 3), (1, 3), (2, 3), (3, 3)])

    def test_a_wrapping_code_fence_and_trailing_spaces_are_removed(self):
        client = fake_client({1: reply('```latex\nQ1. $x$   \n$$a$$\n```'),
                              2: reply(''), 3: reply('end')})
        text, _ = claude_reader.transcribe_pdf(self.pdf, client=client)
        self.assertEqual(text, 'Q1. $x$\n$$a$$\n\nend\n')

    def test_a_refused_page_fails_the_whole_document(self):
        client = fake_client({1: reply('a'), 2: reply('', stop_reason='refusal'), 3: reply('c')})
        with self.assertRaisesRegex(claude_reader.TranscriptionError, 'page 2'):
            claude_reader.transcribe_pdf(self.pdf, client=client)

    def test_a_truncated_page_fails_rather_than_dropping_text(self):
        client = fake_client({1: reply('a'), 2: reply('b', stop_reason='max_tokens'), 3: reply('c')})
        with self.assertRaisesRegex(claude_reader.TranscriptionError, 'too long'):
            claude_reader.transcribe_pdf(self.pdf, client=client)

    def test_a_rejected_key_is_a_credential_error(self):
        client = fake_client({n: api_error(anthropic.AuthenticationError, 401) for n in (1, 2, 3)})
        with self.assertRaises(claude_reader.CredentialError):
            claude_reader.transcribe_pdf(self.pdf, client=client)

    def test_api_failures_become_readable_errors(self):
        for error, message in [(api_error(anthropic.RateLimitError, 429), 'rate limit'),
                               (api_error(anthropic.InternalServerError, 500), 'failed on page'),
                               (anthropic.APIConnectionError(request=httpx2.Request(
                                   'POST', 'https://api.anthropic.com')), 'internet')]:
            with self.subTest(message):
                client = fake_client({n: error for n in (1, 2, 3)})
                with self.assertRaisesRegex(claude_reader.TranscriptionError, message):
                    claude_reader.transcribe_pdf(self.pdf, client=client)

    def test_without_any_credentials_nothing_is_sent(self):
        empty_home = self.directory / 'home'
        with patch.dict('os.environ', {}, clear=True), \
             patch.object(claude_reader, 'KEY_FILE', empty_home / 'key'), \
             patch.object(Path, 'home', return_value=empty_home):
            self.assertFalse(claude_reader.has_credentials())
            with self.assertRaises(claude_reader.CredentialError):
                claude_reader.transcribe_pdf(self.pdf)

    def test_a_saved_key_counts_as_credentials_and_can_be_forgotten(self):
        key_file = self.directory / 'settings' / 'key'
        with patch.dict('os.environ', {}, clear=True), \
             patch.object(claude_reader, 'KEY_FILE', key_file), \
             patch.object(Path, 'home', return_value=self.directory / 'home'):
            claude_reader.save_key('  sk-test  ')
            self.assertEqual(claude_reader.saved_key(), 'sk-test')
            self.assertTrue(claude_reader.has_credentials())
            self.assertEqual(claude_reader.make_client().api_key, 'sk-test')
            claude_reader.forget_key()
            self.assertIsNone(claude_reader.saved_key())
            self.assertFalse(claude_reader.has_credentials())

    def test_the_prompt_asks_for_the_renderers_input_format(self):
        prompt = claude_reader.SYSTEM_PROMPT
        for required in ('$...$', '$$...$$', 'bmatrix', 'vmatrix', '\\boxed', '\\checkmark',
                         '\\therefore', 'Q1.', '# ', 'Do not solve, correct'):
            self.assertIn(required, prompt)


if __name__ == '__main__':
    unittest.main()
