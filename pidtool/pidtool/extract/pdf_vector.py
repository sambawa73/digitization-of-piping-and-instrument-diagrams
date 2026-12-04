"""Extract tags and integrity metrics from PDF drawings.

Pages with real text are read directly (pdfplumber, MIT). Pages with no usable text (scans,
or CAD plots with text drawn as outlines) go to the OCR route (pdf_ocr) unless ocr=False.
"""

from __future__ import annotations

import math
from pathlib import Path

import pdfplumber

from ..conventions import clean_text
from ..integrity import Status, classify
from ..model import ExtractionResult
from ..normalize import TagParser, normalize_key
from .text_candidates import Word, tags_from_words


def _segment_lengths(page) -> list[float]:
    lengths: list[float] = []
    for ln in page.lines:
        lengths.append(math.hypot(ln["x1"] - ln["x0"], ln["bottom"] - ln["top"]))
    for r in page.rects:
        w, h = r["x1"] - r["x0"], r["bottom"] - r["top"]
        lengths += [w, h, w, h]
    for c in page.curves:
        pts = c.get("pts") or []
        for (xa, ya), (xb, yb) in zip(pts, pts[1:]):
            lengths.append(math.hypot(xb - xa, yb - ya))
    return lengths


def _image_cover(page) -> float:
    area = float(page.width * page.height) or 1.0
    covered = 0.0
    for im in page.images:
        x0, x1 = max(im["x0"], 0), min(im["x1"], page.width)
        t, b = max(im["top"], 0), min(im["bottom"], page.height)
        covered += max(x1 - x0, 0) * max(b - t, 0)
    return min(covered / area, 1.0)


def _words(page) -> list[Word]:
    out = []
    # Horizontal text, then vertical text (line numbers along vertical pipes are common).
    for w in page.extract_words(keep_blank_chars=False, use_text_flow=False, extra_attrs=["upright"]):
        text = clean_text(w["text"])
        out.append(Word(text, w["x0"], w["top"], w["x1"], w["bottom"]))
        if not w["upright"]:
            # Rotated text can come out in reverse reading order depending on rotation
            # direction. Offer both; the tag parser rejects the wrong one.
            out.append(Word(text[::-1], w["x0"], w["top"], w["x1"], w["bottom"]))
    return out


def extract_pdf(path: str | Path, parser: TagParser | None = None, ocr: bool = True,
                ocr_engine: str = "rapid-v3") -> ExtractionResult:
    path = Path(path)
    parser = parser or TagParser()
    result = ExtractionResult(document=path.name)
    seen: set[str] = set()
    texts: set[str] = set()
    pdfium_doc = None
    with pdfplumber.open(path) as pdf:
        for i, page in enumerate(pdf.pages, start=1):
            words = _words(page)
            integ = classify(
                path.name, i, n_words=len(words), segment_lengths=_segment_lengths(page),
                image_cover=_image_cover(page), diagonal=math.hypot(page.width, page.height),
            )
            result.integrity.append(integ)
            method, conf_scale, stack_tol = "pdf-text", 1.0, 1.0
            if integ.status == Status.EMPTY.value:
                continue
            if integ.status in (Status.RASTER.value, Status.TEXT_AS_OUTLINES.value):
                if not ocr:
                    integ.reasons.append("not read: OCR switched off")
                    continue
                try:
                    from .pdf_ocr import OCRUnavailable, ocr_words
                    if pdfium_doc is None:
                        import pypdfium2
                        pdfium_doc = pypdfium2.PdfDocument(str(path))
                    scored = ocr_words(pdfium_doc[i - 1], engine=ocr_engine)
                except Exception as e:   # OCR missing or failed: report, do not stop the run
                    integ.reasons.append(f"not read: OCR failed ({e})")
                    continue
                words = [Word(clean_text(w.text), w.x0, w.top, w.x1, w.bottom) for w, _ in scored]
                mean = sum(sc for _, sc in scored) / len(scored) if scored else 0.0
                integ.reasons.append(f"read by OCR ({ocr_engine}): {len(words)} words, mean OCR score {mean:.2f}")
                method, conf_scale, stack_tol = f"pdf-ocr:{ocr_engine}", 0.85, 1.8
            texts.update(w.text for w in words)
            result.words += [[w.text, round(w.x0, 2), round(w.top, 2) + 10000.0 * i, round(w.h, 3)]
                             for w in words]   # pages offset so words on different pages never pair
            for tag in tags_from_words(words, parser, path.name, i, method=method, stack_tol=stack_tol):
                tag.confidence = round(tag.confidence * conf_scale, 3)
                key = normalize_key(tag.tag_number)
                if key in seen:
                    continue
                seen.add(key)
                result.tags.append(tag)
    result.texts = sorted(texts)
    return result
