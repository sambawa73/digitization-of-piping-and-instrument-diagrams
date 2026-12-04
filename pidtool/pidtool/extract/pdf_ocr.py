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


# Engines. Each returns a callable: image (numpy RGB) -> list of (4-point box, text, score).
#   rapid-v3   rapidocr_onnxruntime 1.x, PP-OCRv3 models bundled in the package (default; tested)
#   rapid-v5   rapidocr 3.x with PP-OCRv5 models (downloaded by rapidocr on first use)
#   rapid-v6   rapidocr 3.x with PP-OCRv6 models
#   tesseract  Tesseract 5 via pytesseract (needs the tesseract binary)
ENGINES = ("rapid-v3", "rapid-v5", "rapid-v6", "tesseract")
DEFAULT_ENGINE = "rapid-v3"


@lru_cache(maxsize=4)
def _engine(name: str = DEFAULT_ENGINE):
    if name == "rapid-v3":
        try:
            from rapidocr_onnxruntime import RapidOCR
        except Exception as e:  # pragma: no cover - depends on the install
            raise OCRUnavailable("pip install rapidocr_onnxruntime") from e
        eng = RapidOCR()
        return lambda img: eng(img)[0] or []
    if name in ("rapid-v5", "rapid-v6"):
        try:
            from rapidocr import OCRVersion, RapidOCR
        except Exception as e:  # pragma: no cover
            raise OCRUnavailable("pip install rapidocr onnxruntime") from e
        ver = OCRVersion.PPOCRV5 if name == "rapid-v5" else getattr(OCRVersion, "PPOCRV6")
        params = {"Det.ocr_version": ver, "Rec.ocr_version": ver}
        if name == "rapid-v5":
            # rapidocr 3.10 has no "small" PP-OCRv5 det model for onnxruntime; ask for mobile
            from rapidocr import ModelType
            params.update({"Det.model_type": ModelType.MOBILE, "Rec.model_type": ModelType.MOBILE})
        eng = RapidOCR(params=params)

        def run(img):
            r = eng(img)
            if r is None or getattr(r, "boxes", None) is None:
                return []
            return [(b.tolist(), t, s) for b, t, s in zip(r.boxes, r.txts, r.scores)]
        return run
    if name == "tesseract":
        try:
            import pytesseract
        except Exception as e:  # pragma: no cover
            raise OCRUnavailable("pip install pytesseract, and install the tesseract binary") from e

        def run(img):
            d = pytesseract.image_to_data(img, config="--psm 11", output_type=pytesseract.Output.DICT)
            out = []
            for i, text in enumerate(d["text"]):
                conf = float(d["conf"][i])
                if not text.strip() or conf < 0:
                    continue
                x, y, w, h = d["left"][i], d["top"][i], d["width"][i], d["height"][i]
                out.append(([[x, y], [x + w, y], [x + w, y + h], [x, y + h]], text, conf / 100.0))
            return out
        return run
    raise OCRUnavailable(f"unknown OCR engine {name!r}; choose from {', '.join(ENGINES)}")


_DIGIT_FIX = str.maketrans({"O": "0", "o": "0", "I": "1", "l": "1", "|": "1"})


_STAR_INCH = re.compile(r"(?<=\d)[*\u00b0\u00ba](?=-|$)")


def _fix_digits(token: str) -> str:
    """Common OCR confusions: an inch mark read as '*' (or a degree sign) after a size
    (2*-A1A -> 2"-A1A); inside number groups O->0 and I/l->1 when between digits.
    Letters elsewhere are left alone (they may be real tag letters)."""
    token = _STAR_INCH.sub('"', token)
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


def ocr_words(page, dpi: int = DPI, engine: str = DEFAULT_ENGINE) -> list[tuple[Word, float]]:
    """(word, OCR score) for a pypdfium2 page, in PDF points, y-down."""
    import numpy as np
    eng = _engine(engine)
    scale = dpi / 72.0
    img = np.array(page.render(scale=scale).to_pil().convert("RGB"))
    h, w = img.shape[:2]
    step = TILE_PX - OVERLAP_PX
    seen: list[tuple[str, float, float]] = []
    out: list[tuple[Word, float]] = []
    for ty in range(0, max(h - OVERLAP_PX, 1), step):
        for tx in range(0, max(w - OVERLAP_PX, 1), step):
            tile = img[ty:ty + TILE_PX, tx:tx + TILE_PX]
            for box, text, score in eng(tile):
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
