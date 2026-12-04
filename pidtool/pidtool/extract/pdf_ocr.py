"""OCR route for PDF pages with no usable text: scans, and CAD plots where text was drawn as
vector outlines.

The page is rendered to an image, read with RapidOCR (Apache-2.0, PP-OCR models, runs on
onnxruntime, no cloud service), and the words go through the same tag rules as vector text.
Large sheets are read in overlapping tiles so small text is not shrunk away.

Coordinates are returned in PDF points, y-down, the same frame as pdf_vector words, so the rest
of the pipeline cannot tell the two routes apart except by `method` and lower confidence.
"""

from __future__ import annotations

import re
from functools import lru_cache

from .text_candidates import Word

DPI = 300
TILE_PX = 2400
OVERLAP_PX = 300
MIN_SCORE = 0.5


class OCRUnavailable(RuntimeError):
    pass


@lru_cache(maxsize=1)
def _engine():
    try:
        from rapidocr_onnxruntime import RapidOCR
    except Exception as e:  # pragma: no cover - depends on the install
        raise OCRUnavailable("OCR engine not installed: pip install rapidocr_onnxruntime") from e
    return RapidOCR()


_DIGIT_FIX = str.maketrans({"O": "0", "o": "0", "I": "1", "l": "1", "|": "1"})


def _fix_digits(token: str) -> str:
    """Common OCR confusions inside number groups: O->0, I/l->1 when between digits.
    Letters elsewhere are left alone (they may be real tag letters)."""
    return re.sub(r"(?<=\d)[OoIl|](?=\d)|(?<=\d)[OoIl|]$|(?<=-)[OoIl|](?=\d)",
                  lambda m: m.group(0).translate(_DIGIT_FIX), token)


_GLUED_SPEC = re.compile(r"(?<=\d)(?=[A-Z]{1,3}\d[A-Z0-9]*$)")


def repair_variants(text: str) -> list[str]:
    """Extra readings for common OCR drops: a missing '-' between a number and a trailing
    piping spec (12"-CW-1379CS1 -> 12"-CW-1379-CS1). The tag parser decides which reading,
    if any, is a valid tag."""
    from ..conventions import clean_text
    out = []
    text = clean_text(text)            # OCR may return lower case and look-alike dashes
    if '"' in text or "-" in text:
        fixed = _GLUED_SPEC.sub("-", text)
        if fixed != text:
            out.append(fixed)
    return out


def _split_line(text: str, x0: float, top: float, x1: float, bottom: float, vertical: bool) -> list[Word]:
    """OCR returns text lines; split on spaces into words with proportional positions."""
    parts = text.split()
    if len(parts) <= 1:
        return [Word(_fix_digits(text.strip()), x0, top, x1, bottom)]
    total = sum(len(p) for p in parts) + len(parts) - 1
    out, pos = [], 0
    for p in parts:
        a, b = pos / total, (pos + len(p)) / total
        if vertical:
            out.append(Word(_fix_digits(p), x0, top + a * (bottom - top), x1, top + b * (bottom - top)))
        else:
            out.append(Word(_fix_digits(p), x0 + a * (x1 - x0), top, x0 + b * (x1 - x0), bottom))
        pos += len(p) + 1
    return out


def ocr_words(page, dpi: int = DPI) -> list[tuple[Word, float]]:
    """(word, OCR score) for a pypdfium2 page, in PDF points, y-down."""
    import numpy as np
    eng = _engine()
    scale = dpi / 72.0
    img = np.array(page.render(scale=scale).to_pil().convert("RGB"))
    h, w = img.shape[:2]
    step = TILE_PX - OVERLAP_PX
    seen: list[tuple[str, float, float]] = []
    out: list[tuple[Word, float]] = []
    for ty in range(0, max(h - OVERLAP_PX, 1), step):
        for tx in range(0, max(w - OVERLAP_PX, 1), step):
            tile = img[ty:ty + TILE_PX, tx:tx + TILE_PX]
            res, _ = eng(tile)
            for box, text, score in res or []:
                score = float(score)
                if score < MIN_SCORE or not text.strip():
                    continue
                xs = [p[0] + tx for p in box]
                ys = [p[1] + ty for p in box]
                x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
                cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
                # same text found again in the overlap of two tiles
                if any(t == text and abs(cx - a) < 20 and abs(cy - b) < 20 for t, a, b in seen):
                    continue
                seen.append((text, cx, cy))
                vertical = (y1 - y0) > 1.5 * (x1 - x0) and len(text.strip()) > 2
                for wd in _split_line(text, x0 / scale, y0 / scale, x1 / scale, y1 / scale, vertical):
                    if vertical:
                        # tags_from_words joins rows by text height; give vertical text its
                        # glyph height (the box width) so it is not mistaken for a tall word
                        wd = Word(wd.text, wd.x0, wd.top, wd.x0 + (wd.bottom - wd.top), wd.top + (x1 - x0) / scale)
                    out.append((wd, score))
                    for alt in repair_variants(wd.text):
                        out.append((Word(alt, wd.x0, wd.top, wd.x1, wd.bottom), score * 0.9))
    return out
