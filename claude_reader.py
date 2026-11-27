"""Transcribe a PDF into the renderer's text + LaTeX input with Claude's vision.

Reading a PDF's own text layer loses everything that is drawn rather than
typed: matrix brackets, fraction bars, boxes, and symbols such as arrows or
check marks rendered as pen strokes. Claude reads each page as an image
instead, and writes it back in the format handwrite.py takes: prose, inline
math in $...$, display math in $$...$$.

This is opt-in and not local: every page image is sent to the Anthropic API
and billed to the key used. Credentials come from ANTHROPIC_API_KEY,
ANTHROPIC_AUTH_TOKEN, an ``ant auth login`` profile, or a key saved by the app
in ~/.handwriting/anthropic_api_key. Free of GUI dependencies.
"""
import base64
import os
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path

MODEL = 'claude-opus-5-5'
# Server-side refusal fallback: a page the model declines is re-run on the
# API's default fallback model inside the same call, instead of failing.
FALLBACK_BETA = 'server-side-fallback-2026-07-01'
EFFORT = 'high'          # transcription errors are costly; 'medium' is cheaper
MAX_TOKENS = 32000       # one page of output plus thinking, streamed
LONG_EDGE_PX = 2000      # page image size; small subscripts stay legible
WORKERS = 4              # pages transcribed at the same time
# Claude Opus 5.5 list prices in USD per million tokens, for the cost estimate.
INPUT_PRICE, OUTPUT_PRICE = 4.00, 20.00

KEY_FILE = Path.home() / '.handwriting' / 'anthropic_api_key'

SYSTEM_PROMPT = r"""You transcribe one page of a document, usually maths, into the plain-text input of a handwriting renderer. Reply with the transcription only: no preamble, no notes, no code fences.

Input format the renderer understands:
- Prose is plain text. Each line becomes one written line, so join lines that were wrapped only to fit the page, and keep separate lines for separate statements, steps and list items. Follow reading order: top to bottom, and left to right for things side by side.
- Inline maths goes in $...$. Anything displayed on its own line or block goes in $$...$$ on its own lines: matrices, vectors, determinants, fractions stacked over a bar, row-reduction steps, long equation chains. Use LaTeX that KaTeX renders.
- Put every mathematical symbol inside $...$, even in the middle of prose, because the handwriting font has no text glyphs for them: "Let $T : V \to W$ be ...", "$\therefore$ ...", "Check: ... $\checkmark$".
- Matrices and column vectors: \begin{bmatrix} ... \end{bmatrix}. Augmented matrices: \left[\begin{array}{cc|c} ... \end{array}\right]. Determinants: \begin{vmatrix} ... \end{vmatrix}. Boxed answers: \boxed{...}. Fractions inside a matrix or vector: \dfrac, so they stay full size.
- Keep words out of $$...$$ where you can, because the page is narrow: a lead-in such as "Check:" or "Take" goes as prose on the line before the display, and a remark written after an equation (such as "i.e. Rank + Nullity = dim V") goes on its own line after it. Use \text{...} only for words that are part of a formula, such as inside \boxed{...}.
- A row operation written beside or above a matrix stays in the same display as that matrix, in the order shown, e.g. $$R_2 \to R_2 + 4R_1 \qquad \begin{bmatrix} 2 & -1 \\ 0 & 0 \end{bmatrix}$$ or, when drawn over an arrow, \xrightarrow{R_2 \to R_2 + 4R_1}.
- Symbols: → \to, ⇒ \Rightarrow, ⇔ \Leftrightarrow, ↔ \leftrightarrow, ∴ \therefore, ∈ \in, ∉ \notin, ≠ \neq, ≤ \le, ≥ \ge, ± \pm, × \times, ✓ \checkmark, ∞ \infty, ⊆ \subseteq.
- A question or problem label starts its line exactly as printed ("Q1.", "1.", "Problem 3", "1.4 #14"), followed on the same line by the start of the question.
- The document title, subtitle and section headings (such as "Part A") each go on their own line starting with "# ", as plain text without maths.
- Leave out page numbers and footers (such as "1 / 13"), ruled lines, margins, underlines and separator lines.

Transcribe exactly what is written. Do not solve, correct, complete, reword, summarise or reorder anything, and keep any mistakes. Write [illegible] for anything you cannot read. If the page is blank, reply with nothing."""


class TranscriptionError(RuntimeError):
    """Claude could not transcribe the PDF."""


class CredentialError(TranscriptionError):
    """No API key was found, or the key was rejected."""


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0

    @property
    def cost(self):
        """Approximate USD cost at Claude Opus 5.5 list prices."""
        return (self.input_tokens * INPUT_PRICE + self.output_tokens * OUTPUT_PRICE) / 1e6


def saved_key():
    try:
        key = KEY_FILE.read_text(encoding='utf-8').strip()
    except OSError:
        return None
    return key or None


def save_key(key):
    KEY_FILE.parent.mkdir(parents=True, exist_ok=True)
    KEY_FILE.write_text(key.strip() + '\n', encoding='utf-8')


def forget_key():
    KEY_FILE.unlink(missing_ok=True)


def has_credentials():
    """True when the SDK can find credentials, or the app saved a key."""
    if os.environ.get('ANTHROPIC_API_KEY') or os.environ.get('ANTHROPIC_AUTH_TOKEN'):
        return True
    if os.environ.get('ANTHROPIC_PROFILE') or (Path.home() / '.config' / 'anthropic').is_dir():
        return True
    return saved_key() is not None


def make_client(api_key=None):
    """An Anthropic client: an explicit or saved key, else the SDK's own lookup."""
    try:
        import anthropic
    except ImportError as error:
        raise TranscriptionError('Reading PDFs with Claude needs the Anthropic SDK. '
                                 'Install it with: python -m pip install anthropic') from error
    key = api_key or (None if os.environ.get('ANTHROPIC_API_KEY') else saved_key())
    return anthropic.Anthropic(api_key=key) if key else anthropic.Anthropic()


def render_pages(path):
    """Each page of the PDF as PNG bytes, longest edge LONG_EDGE_PX."""
    import pymupdf
    try:
        document = pymupdf.open(path)
    except Exception as error:
        raise TranscriptionError(f'Could not open {Path(path).name} as a PDF ({error}).') from error
    with document:
        if not document.is_pdf:
            raise TranscriptionError(f'{Path(path).name} is not a PDF.')
        if document.needs_pass:
            raise TranscriptionError(f'{Path(path).name} is password-protected.')
        pages = []
        for page in document:
            zoom = LONG_EDGE_PX / max(page.rect.width, page.rect.height)
            pixmap = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
            pages.append(pixmap.tobytes('png'))
    if not pages:
        raise TranscriptionError(f'{Path(path).name} has no pages.')
    return pages


FENCE_RE = re.compile(r'^```[a-zA-Z]*\n(.*)\n```$', re.DOTALL)


def _tidy(text):
    """The reply as renderer input: no wrapping code fence, no trailing spaces."""
    text = text.strip()
    match = FENCE_RE.match(text)
    if match:
        text = match.group(1).strip()
    return '\n'.join(line.rstrip() for line in text.splitlines()).strip()


def transcribe_page(client, png, number, total):
    """One page image to renderer input, and the tokens it used."""
    import anthropic
    image = base64.standard_b64encode(png).decode('ascii')
    try:
        with client.beta.messages.stream(
                model=MODEL,
                max_tokens=MAX_TOKENS,
                betas=[FALLBACK_BETA],
                fallbacks='default',
                output_config={'effort': EFFORT},
                system=SYSTEM_PROMPT,
                messages=[{'role': 'user', 'content': [
                    {'type': 'image',
                     'source': {'type': 'base64', 'media_type': 'image/png', 'data': image}},
                    {'type': 'text', 'text': f'Transcribe page {number} of {total}.'},
                ]}]) as stream:
            message = stream.get_final_message()
    except anthropic.AuthenticationError as error:
        raise CredentialError('The Anthropic API key was rejected. Check it and try again.') from error
    except anthropic.PermissionDeniedError as error:
        raise TranscriptionError(f'This API key cannot use {MODEL}: {error.message}') from error
    except anthropic.RateLimitError as error:
        raise TranscriptionError('The Anthropic API rate limit was reached. Wait a minute '
                                 'and try again.') from error
    except anthropic.BadRequestError as error:
        raise TranscriptionError(f'Page {number} was rejected: {error.message}') from error
    except anthropic.APIStatusError as error:
        raise TranscriptionError(f'The Anthropic API failed on page {number} '
                                 f'({error.status_code}). Try again later.') from error
    except anthropic.APIConnectionError as error:
        raise TranscriptionError('Could not reach the Anthropic API. Check your internet '
                                 'connection.') from error
    except TypeError as error:
        # The SDK raises this, before sending anything, when no credentials resolve.
        if 'authentication' not in str(error):
            raise
        raise CredentialError('No Anthropic API key was found.') from error
    if message.stop_reason == 'refusal':
        raise TranscriptionError(f'Claude declined to transcribe page {number}.')
    if message.stop_reason == 'max_tokens':
        raise TranscriptionError(f'Page {number} was too long to transcribe in one reply.')
    text = ''.join(block.text for block in message.content if block.type == 'text')
    usage = Usage(message.usage.input_tokens, message.usage.output_tokens)
    return _tidy(text), usage


def transcribe_pdf(path, client=None, progress=None, workers=WORKERS):
    """Transcribe every page, a few at a time; return (text, Usage).

    ``progress(done, total)`` is called from worker threads as pages finish.
    The first failure stops the whole transcription: a document with a page
    silently missing would be worse than none.
    """
    if client is None and not has_credentials():
        raise CredentialError('No Anthropic API key was found. Set ANTHROPIC_API_KEY '
                                 'or enter a key in the app.')
    pages = render_pages(path)
    client = client or make_client()
    total = len(pages)
    results, usage, done = [None] * total, Usage(), 0
    if progress:
        progress(0, total)
    pool = ThreadPoolExecutor(max_workers=max(1, min(workers, total)))
    try:
        futures = {pool.submit(transcribe_page, client, png, index + 1, total): index
                   for index, png in enumerate(pages)}
        for future in as_completed(futures):
            text, page_usage = future.result()
            results[futures[future]] = text
            usage.input_tokens += page_usage.input_tokens
            usage.output_tokens += page_usage.output_tokens
            done += 1
            if progress:
                progress(done, total)
    except BaseException:
        pool.shutdown(wait=False, cancel_futures=True)  # report now; stop queued pages
        raise
    pool.shutdown()
    text = '\n\n'.join(page for page in results if page)
    if not text:
        raise TranscriptionError(f'Claude found no writing in {Path(path).name}.')
    return text + '\n', usage
