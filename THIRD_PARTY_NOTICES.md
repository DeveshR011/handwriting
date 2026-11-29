# Third-party assets

The root MIT license covers original project code and documentation. Bundled
third-party assets retain their own licenses and copyright notices:

- Handwriting fonts in `fonts/`: SIL Open Font License 1.1. See `fonts/OFL.txt`
  for the license and copyright notices extracted from the supplied fonts.
- KaTeX JavaScript and CSS in `assets/katex/`: MIT; see `assets/katex/LICENSE`.
- KaTeX fonts in `assets/katex/fonts/`: SIL Open Font License 1.1;
  see `assets/katex/fonts/OFL.txt`.

Python packages installed from `requirements.txt` are not bundled in this
repository; each keeps its own license:

- Playwright: Apache License 2.0 (it downloads Chromium, BSD-style licenses).
- PyMuPDF: GNU AGPL v3.0 (or a commercial license from Artifex). It is used to
  read PDF input and to make the phone-photo pages. If you distribute this
  project bundled together with PyMuPDF, the AGPL's terms apply to that
  distribution.
- fontTools: MIT. Pillow: MIT-CMU (HPND). NumPy: BSD 3-Clause.
- Anthropic Python SDK: MIT.

Personal handwriting samples and generated custom fonts are excluded from Git
by default. Contributors must have permission to share any new assets and
include their license notices.
