"""Make extracted text clean enough to search and to quote.

Text from PDFs is messy: words broken across lines ("embed-\\nding"), single line
breaks in the middle of sentences, odd spaces, invisible characters. Garbage text
gives garbage embeddings, and an answer that quotes it looks broken.

Rules (in order):
  1. Unicode NFKC: "ﬁ" (one ligature character) -> "fi", full-width digits -> digits
  2. remove control characters (NUL etc.) except newlines and tabs
  3. join words hyphenated at a line end:  "embed-\\nding" -> "embedding"
  4. a single newline inside a paragraph -> a space; a blank line stays a paragraph break
  5. squeeze runs of spaces; strip each paragraph; drop empty paragraphs
"""

import re
import unicodedata

PARAGRAPH_BREAK = re.compile(r"\n\s*\n")
HYPHEN_AT_LINE_END = re.compile(r"(\w)-\n(\w)")
SPACES = re.compile(r"[ \t\u00a0]+")  # \u00a0 = no-break space


def clean_text(raw: str) -> str:
    text = unicodedata.normalize("NFKC", raw)
    text = "".join(ch for ch in text if ch in "\n\t" or unicodedata.category(ch)[0] != "C")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = HYPHEN_AT_LINE_END.sub(r"\1\2", text)
    paragraphs = []
    for block in PARAGRAPH_BREAK.split(text):
        line = SPACES.sub(" ", block.replace("\n", " ")).strip()
        if line:
            paragraphs.append(line)
    return "\n\n".join(paragraphs)
