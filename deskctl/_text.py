"""Text normalization shared by the OCR, UI Automation and window searches."""

import re
import unicodedata


def normalize_text(text: str) -> str:
    """Lowercase, without accents and with single spaces (for matching)."""
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    stripped = "".join(c for c in decomposed if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", stripped).strip()
