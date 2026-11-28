"""Local text/LaTeX editor for the handwriting PDF renderer. Run: python app.py."""
import os
import queue
import subprocess
import sys
import tempfile
import threading
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import filedialog, messagebox, scrolledtext, simpledialog, ttk

import claude_reader
import pdf_text
from hands import available_styles, find_hand, install_hand

HERE = Path(__file__).resolve().parent
SAMPLE = r"""My handwritten notes

Type or paste your text here, or open a text file.
Inline math goes between dollar signs: $a^2 + b^2 = c^2$.

For a larger equation, use double dollar signs:
$$
x = \frac{-b \pm \sqrt{b^2 - 4ac}}{2a}
$$
"""


def render_document(text, output, font=None, hand_math=True, cleanup=False, photo=False):
    """Render in an isolated process; keep input and intermediate HTML temporary."""
    font = font or available_styles()[0]
    hand = find_hand(font)
    font_options = list(hand.options) if hand else ['--font', font]
    with tempfile.TemporaryDirectory(prefix='handwriting-') as directory:
        source = Path(directory) / 'input.txt'
        source.write_text(text, encoding='utf-8')
        command = [sys.executable, str(HERE / 'handwrite.py'), str(source),
                   str(output), *font_options, '--keep-html',
                   str(Path(directory) / 'render.html')]
        if hand_math:
            command.append('--hand-math')
        if not cleanup:
            command.append('--clean')
        if photo:
            command.append('--photo')
        env = {**os.environ, 'PYTHONIOENCODING': 'utf-8'}
        result = subprocess.run(command, capture_output=True, text=True, env=env,
                                encoding='utf-8', errors='replace', timeout=600)
        if result.returncode:
            raise RuntimeError(result.stderr.strip() or result.stdout.strip()
                               or 'PDF generation failed.')
        return result.stderr.strip()


class HandwritingApp:
    def __init__(self, root):
        self.root = root
        self.results = queue.Queue()
        self.busy = False
        self.output = None
        root.title('Handwriting — Text and math to PDF')
        root.geometry('880x720')
        root.minsize(650, 500)
        frame = ttk.Frame(root, padding=20)
        frame.pack(fill='both', expand=True)
        ttk.Label(frame, text='Turn your notes into handwriting',
                  font=('', 20, 'bold')).pack(anchor='w')
        ttk.Label(frame, text='Paste text, or open a UTF-8 .txt, .md, or .tex file or a PDF. '
                  'Everything is processed on your computer, except PDFs read with Claude.',
                  wraplength=800).pack(anchor='w', pady=(8, 14))
        toolbar = ttk.Frame(frame)
        toolbar.pack(fill='x')
        self.open_file_button = ttk.Button(toolbar, text='Open text / math / PDF file…',
                                           command=self.open_file)
        self.open_file_button.pack(side='left')
        ttk.Label(toolbar, text='Handwriting style').pack(side='left', padx=(20, 8))
        styles = available_styles()
        self.font = tk.StringVar(value=styles[0])
        self.styles = ttk.Combobox(toolbar, textvariable=self.font, values=styles,
                                   state='readonly', width=24)
        self.styles.pack(side='left')
        ttk.Button(toolbar, text='Add .ttf font…', command=self.add_font).pack(side='left', padx=(8, 0))
        self.editor = scrolledtext.ScrolledText(frame, wrap='word', undo=True,
                                               font=('TkFixedFont', 13), padx=12, pady=12)
        self.editor.pack(fill='both', expand=True, pady=14)
        self.editor.insert('1.0', SAMPLE)
        ttk.Label(frame, text=r'Math: $x^2$ inline, $$\frac{a}{b}$$ on its own line. '
                  'Without Claude, a PDF must have selectable text and its math comes in as plain '
                  'characters. Full LaTeX documents, Word, and image imports are not supported.',
                  wraplength=800).pack(anchor='w')
        self.hand_math = tk.BooleanVar(value=True)
        self.cleanup = tk.BooleanVar(value=False)
        self.photo = tk.BooleanVar(value=True)
        self.use_claude = tk.BooleanVar(value=True)
        ttk.Checkbutton(frame, text='Read PDFs with Claude for exact math and symbols '
                        '(sends page images to Anthropic, billed to your API key)',
                        variable=self.use_claude).pack(anchor='w', pady=(12, 0))
        ttk.Checkbutton(frame, text='Use handwriting for math characters '
                        '(unsupported symbols stay typeset)', variable=self.hand_math).pack(anchor='w')
        ttk.Checkbutton(frame, text='Clean up duplicated text from a messy paste',
                        variable=self.cleanup).pack(anchor='w')
        ttk.Checkbutton(frame, text='Make it look like phone photos of the pages '
                        '(darker, uneven light, slight bend; text is not selectable)',
                        variable=self.photo).pack(anchor='w')
        actions = ttk.Frame(frame)
        actions.pack(fill='x', pady=(14, 8))
        self.generate = ttk.Button(actions, text='Save handwritten PDF…', command=self.save)
        self.generate.pack(side='left')
        self.open_button = ttk.Button(actions, text='Open PDF', command=self.open_pdf, state='disabled')
        self.open_button.pack(side='left', padx=8)
        self.status = tk.StringVar(value='Ready')
        ttk.Label(frame, textvariable=self.status, wraplength=800).pack(anchor='w')
        root.protocol('WM_DELETE_WINDOW', self.close)

    def open_file(self):
        path = filedialog.askopenfilename(filetypes=[
            ('Text, LaTeX, or PDF', '*.txt *.md *.tex *.pdf'),
            ('PDF document', '*.pdf'), ('Text and LaTeX', '*.txt *.md *.tex')])
        if not path:
            return
        path = Path(path)
        if path.suffix.lower() != '.pdf':
            try:
                text = path.read_text(encoding='utf-8-sig')
            except (OSError, UnicodeError) as error:
                messagebox.showerror('Cannot open file', f'Choose a UTF-8 text file.\n\n{error}')
                return
            self.set_text(text, f'Loaded {path.name}')
        elif self.use_claude.get():
            self.read_pdf_with_claude(path)
        else:
            self.read_pdf_text(path)

    def set_text(self, text, status):
        self.editor.delete('1.0', 'end')
        self.editor.insert('1.0', text)
        self.status.set(status)

    def read_pdf_text(self, path, why=''):
        """The PDF's own text layer: local and instant, but drawn math is lost."""
        try:
            text = pdf_text.extract_text(path)
        except pdf_text.PdfTextError as error:
            messagebox.showerror('Cannot read PDF', str(error))
            return
        self.set_text(text, f'{why}Loaded only the typed text of {path.name}: brackets, '
                      'fraction bars and other drawn math are missing.')
        # A status line is easy to miss, and the loss is easy to miss too: the
        # numbers are all there, only the brackets and bars around them are not.
        messagebox.showwarning(
            'Drawn math is missing',
            f'{why}Only the typed text of {path.name} was loaded.\n\n'
            'Anything drawn on the page rather than typed (matrix and vector '
            'brackets, fraction bars, square roots, boxes, arrows) is not part of '
            'that text, so it is missing from the editor. Check the text and add '
            'the math before generating.\n\n'
            'To read the drawn math as well, tick "Read PDFs with Claude" and paste '
            'an Anthropic API key when asked.', parent=self.root)

    def ask_for_key(self):
        """(proceed, key): an API key typed now, or None to use the saved/SDK one."""
        if claude_reader.has_credentials():
            return True, None
        key = simpledialog.askstring(
            'Anthropic API key',
            'Reading PDFs with Claude needs an Anthropic API key (console.anthropic.com).\n'
            'Page images are sent to Anthropic and billed to this key.\n\n'
            'Paste the key, or Cancel to use the PDF\'s own text instead:',
            show='•', parent=self.root)
        if not key or not key.strip():
            return False, None
        if messagebox.askyesno('Remember this key?',
                               f'Save the key in {claude_reader.KEY_FILE} so the app '
                               'does not ask again?', parent=self.root):
            claude_reader.save_key(key)
        return True, key.strip()

    def read_pdf_with_claude(self, path):
        proceed, key = self.ask_for_key()
        if not proceed:
            self.read_pdf_text(path, 'No API key was given, so Claude did not read the PDF. ')
            return
        self.set_busy(True)
        self.status.set(f'Sending {path.name} to Claude…')
        events = queue.Queue()

        def work():
            try:
                client = claude_reader.make_client(key)
                text, usage = claude_reader.transcribe_pdf(
                    path, client=client,
                    progress=lambda done, total: events.put(('progress', done, total)))
                events.put(('done', text, usage))
            except claude_reader.TranscriptionError as error:
                events.put(('error', str(error),
                            isinstance(error, claude_reader.CredentialError)))
            except Exception as error:  # report anything else instead of dying silently
                events.put(('error', f'{type(error).__name__}: {error}', False))

        def poll():
            try:
                while True:
                    kind, *data = events.get_nowait()
                    if kind == 'progress':
                        done, total = data
                        self.status.set(f'Claude is reading {path.name}: '
                                        f'{done} of {total} pages done…')
                        continue
                    self.set_busy(False)
                    if kind == 'done':
                        text, usage = data
                        self.set_text(text, f'Claude read {path.name} '
                                      f'({usage.input_tokens:,} input + {usage.output_tokens:,} '
                                      f'output tokens, about ${usage.cost:.2f}). '
                                      'Check it, then save.')
                    else:
                        self.claude_failed(path, *data)
                    return
            except queue.Empty:
                self.root.after(150, poll)

        threading.Thread(target=work, daemon=True).start()
        self.root.after(150, poll)

    def claude_failed(self, path, message, bad_key):
        if bad_key:
            claude_reader.forget_key()  # ask afresh next time
        self.status.set('Claude could not read the PDF.')
        if messagebox.askyesno('Claude could not read the PDF',
                               f'{message}\n\nLoad the PDF\'s own text instead? '
                               'Drawn math and symbols will be missing.', parent=self.root):
            self.read_pdf_text(path, 'Claude could not read the PDF. ')

    def set_busy(self, busy):
        self.busy = busy
        state = 'disabled' if busy else 'normal'
        self.generate.config(state=state)
        self.open_file_button.config(state=state)

    def add_font(self):
        paths = filedialog.askopenfilenames(title='Choose 1–4 .ttf files of one handwriting',
                                            filetypes=[('TrueType font', '*.ttf')])
        if not paths:
            return
        try:
            hand = install_hand(paths)
        except (ValueError, OSError) as error:
            messagebox.showerror('Cannot use this font', str(error))
            return
        self.styles.config(values=available_styles())
        self.font.set(hand.display)
        self.status.set(f'Added handwriting "{hand.display}". '
                        'It stays in the list next time you open the app.')

    def save(self):
        if self.busy:
            return
        text = self.editor.get('1.0', 'end-1c')
        if not text.strip():
            messagebox.showinfo('Add some text', 'Type some text or open a file first.')
            return
        output = filedialog.asksaveasfilename(defaultextension='.pdf',
                    initialfile='handwritten-notes.pdf', filetypes=[('PDF document', '*.pdf')])
        if not output:
            return
        options = (text, output, self.font.get(), self.hand_math.get(), self.cleanup.get(),
                   self.photo.get())
        self.busy = True
        self.generate.config(state='disabled')
        self.open_button.config(state='disabled')
        self.status.set('Creating your handwritten PDF…')

        def work():
            try:
                notes = render_document(*options)
                self.results.put((output, notes, None))
            except Exception as error:
                self.results.put((None, '', str(error)))

        threading.Thread(target=work, daemon=True).start()
        self.root.after(100, self.poll)

    def poll(self):
        try:
            output, notes, error = self.results.get_nowait()
        except queue.Empty:
            self.root.after(100, self.poll)
            return
        self.busy = False
        self.generate.config(state='normal')
        if error:
            self.status.set('Could not create PDF. See the error for details.')
            messagebox.showerror('Rendering failed', error)
            return
        self.output = Path(output)
        self.open_button.config(state='normal')
        self.status.set(f'Saved {output}')
        if notes:
            messagebox.showwarning('PDF saved — review rendering notes', notes)

    def open_pdf(self):
        if self.output:
            webbrowser.open(self.output.resolve().as_uri())

    def close(self):
        if self.busy:
            messagebox.showinfo('Still working', 'Please wait for the current PDF to finish.')
            return
        self.root.destroy()


if __name__ == '__main__':
    root = tk.Tk()
    HandwritingApp(root)
    root.mainloop()
