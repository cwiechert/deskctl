"""Text recognition with the OCR engine built into Windows 10/11.

Needs the ``ocr`` extra (``pip install "deskctl[ocr]"``, the ``winrt``
packages).  Recognizes the languages installed in Windows (Settings > Time
& language > Language & region); ``available_languages()`` lists them.

Boxes are ``[left, top, width, height]`` in screen pixels.
"""

import asyncio
import concurrent.futures
import re
from typing import Dict, List, Optional

import cv2
import numpy as np

from ._text import normalize_text
from .screen import RegionLike, capture, clip_region

__all__ = [
    "OcrUnavailableError",
    "available_languages",
    "read_text",
    "find_text",
    "normalize_text",
]

INSTALL_HINT = 'pip install "deskctl[ocr]"'


class OcrUnavailableError(RuntimeError):
    """The Windows OCR packages or the requested language are missing."""


def _winrt():
    """Imports the WinRT modules (lazily: they are an optional extra)."""
    try:
        import winrt.windows.globalization as glob
        import winrt.windows.graphics.imaging as imaging
        import winrt.windows.media.ocr as ocr
        import winrt.windows.storage.streams as streams
    except ImportError as exc:
        raise OcrUnavailableError(
            f"OCR needs the Windows OCR packages: {INSTALL_HINT}"
        ) from exc
    return ocr, imaging, streams, glob


def available_languages() -> List[str]:
    """OCR languages installed in Windows, e.g. ``["en-US", "es-ES"]``."""
    ocr, _imaging, _streams, _glob = _winrt()
    return [lang.language_tag for lang in ocr.OcrEngine.available_recognizer_languages]


_engines: Dict[str, object] = {}


def _engine(lang: Optional[str]):
    """An OCR engine for *lang* (``None`` = the user's Windows languages)."""
    key = (lang or "").lower()
    if key in _engines:
        return _engines[key]
    ocr, _imaging, _streams, glob = _winrt()
    if lang:
        engine = ocr.OcrEngine.try_create_from_language(glob.Language(lang))
    else:
        engine = ocr.OcrEngine.try_create_from_user_profile_languages()
    if engine is None:
        raise OcrUnavailableError(
            f"OCR language {lang!r} is not installed in Windows. Installed: "
            f"{', '.join(available_languages()) or 'none'}. Add it in Settings > "
            "Time & language > Language & region."
        )
    _engines[key] = engine
    return engine


def _run(awaitable_factory):
    """Runs a WinRT async operation to completion, also inside Jupyter."""

    async def runner():
        return await awaitable_factory()

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(runner())
    # An event loop is already running in this thread (e.g. a notebook).
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(lambda: asyncio.run(runner())).result()


def _recognize(bgr: np.ndarray, lang: Optional[str]):
    ocr, imaging, streams, _glob = _winrt()
    engine = _engine(lang)
    bgra = np.ascontiguousarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2BGRA))
    height, width = bgra.shape[:2]
    writer = streams.DataWriter()
    writer.write_bytes(bgra.tobytes())
    bitmap = imaging.SoftwareBitmap.create_copy_from_buffer(
        writer.detach_buffer(),
        imaging.BitmapPixelFormat.BGRA8,
        width,
        height,
        imaging.BitmapAlphaMode.PREMULTIPLIED,
    )
    result = _run(lambda: engine.recognize_async(bitmap))
    return result, engine.recognizer_language.language_tag


def _auto_upscale(width: int, height: int, max_dim: int) -> float:
    """2x for small regions (small UI fonts read better), 1x for big ones."""
    factor = 2.0 if width * height <= 1_500_000 else 1.0
    return min(factor, max_dim / max(width, height))


def read_text(
    region: RegionLike = None,
    lang: Optional[str] = "es",
    upscale: Optional[float] = None,
    image: Optional[np.ndarray] = None,
) -> dict:
    """Reads the text in *region* of the screen.

    Args:
        region: Area to read (default: the whole desktop).  Smaller regions
            are faster and more accurate.
        lang: OCR language tag (``"es"``, ``"en"``, ``"en-US"``...) or
            ``None`` for the user's Windows languages.
        upscale: Enlarge the image before OCR (default: 2x for regions up to
            ~1.5 MP, 1x above).
        image: BGR image of *region* to read instead of capturing.

    Returns:
        ``{"region", "lang", "text", "lines": [{"text", "box",
        "words": [{"text", "box"}]}]}``, lines in reading order.

    Raises:
        OcrUnavailableError: If the OCR packages or the language are missing.
    """
    reg = clip_region(region)
    img = capture(reg) if image is None else image
    ocr, _imaging, _streams, _glob = _winrt()
    max_dim = int(ocr.OcrEngine.max_image_dimension)
    height, width = img.shape[:2]
    factor = _auto_upscale(width, height, max_dim) if upscale is None else float(upscale)
    factor = min(factor, max_dim / max(width, height))
    if factor != 1.0:
        size = (max(1, round(width * factor)), max(1, round(height * factor)))
        interpolation = cv2.INTER_CUBIC if factor > 1 else cv2.INTER_AREA
        img = cv2.resize(img, size, interpolation=interpolation)

    result, tag = _recognize(img, lang)

    def to_screen(rect) -> List[int]:
        left = reg.left + rect.x / factor
        top = reg.top + rect.y / factor
        return [
            int(round(left)),
            int(round(top)),
            max(1, int(round(rect.width / factor))),
            max(1, int(round(rect.height / factor))),
        ]

    lines = []
    for line in result.lines:
        words = [{"text": w.text, "box": to_screen(w.bounding_rect)} for w in line.words]
        if not words:
            continue
        lines.append({"text": line.text, "box": _union([w["box"] for w in words]), "words": words})
    return {
        "region": [reg.left, reg.top, reg.width, reg.height],
        "lang": tag,
        "text": "\n".join(line["text"] for line in lines),
        "lines": lines,
    }


def _union(boxes: List[List[int]]) -> List[int]:
    left = min(b[0] for b in boxes)
    top = min(b[1] for b in boxes)
    right = max(b[0] + b[2] for b in boxes)
    bottom = max(b[1] + b[3] for b in boxes)
    return [left, top, right - left, bottom - top]


def _word_spans(words: List[str], normalize: bool):
    """Joined line text and the (start, end) character span of each word."""
    spans = []
    parts = []
    position = 0
    for word in words:
        token = normalize_text(word) if normalize else word
        spans.append((position, position + len(token)))
        parts.append(token)
        position += len(token) + 1
    return " ".join(parts), spans


def find_text(
    query: str,
    region: RegionLike = None,
    lang: Optional[str] = "es",
    exact: bool = False,
    ocr_result: Optional[dict] = None,
) -> List[dict]:
    """Finds *query* in the text of *region* (one match per occurrence).

    By default the search ignores case and accents and matches inside words
    ("guard" finds "Guardar").  With *exact*, it is case and accent
    sensitive and matches whole words only.  Phrases are matched within a
    line.

    Args:
        query: Text to look for (a word or a phrase).
        region: Area to search (default: the whole desktop).
        lang: OCR language (see ``read_text``).
        exact: Whole words, case and accent sensitive.
        ocr_result: A ``read_text`` result to search instead of reading.

    Returns:
        Matches in reading order, each ``{"text", "line", "box", "center"}``.
    """
    data = ocr_result if ocr_result is not None else read_text(region, lang)
    needle = re.sub(r"\s+", " ", query).strip() if exact else normalize_text(query)
    if not needle:
        raise ValueError("The text to find is empty.")
    matches = []
    for line in data["lines"]:
        words = line["words"]
        joined, spans = _word_spans([w["text"] for w in words], normalize=not exact)
        start = joined.find(needle)
        while start != -1:
            end = start + len(needle)
            covered = [i for i, (s, e) in enumerate(spans) if s < end and e > start]
            whole = covered and spans[covered[0]][0] == start and spans[covered[-1]][1] == end
            if covered and (whole or not exact):
                box = _union([words[i]["box"] for i in covered])
                matches.append(
                    {
                        "text": " ".join(words[i]["text"] for i in covered),
                        "line": line["text"],
                        "box": box,
                        "center": [box[0] + box[2] // 2, box[1] + box[3] // 2],
                    }
                )
            start = joined.find(needle, end if covered else start + 1)
    return matches
