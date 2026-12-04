"""Extract tags and integrity metrics from vector PDF drawings (pdfplumber, MIT)."""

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


def extract_pdf(path: str | Path, parser: TagParser | None = None) -> ExtractionResult:
    path = Path(path)
    parser = parser or TagParser()
    result = ExtractionResult(document=path.name)
    seen: set[str] = set()
    texts: set[str] = set()
    with pdfplumber.open(path) as pdf:
        for i, page in enumerate(pdf.pages, start=1):
            words = _words(page)
            integ = classify(
                path.name, i, n_words=len(words), segment_lengths=_segment_lengths(page),
                image_cover=_image_cover(page), diagonal=math.hypot(page.width, page.height),
            )
            result.integrity.append(integ)
            if integ.status in (Status.RASTER.value, Status.EMPTY.value, Status.TEXT_AS_OUTLINES.value):
                continue  # nothing reliable to read as text; routed elsewhere
            texts.update(w.text for w in words)
            result.words += [[w.text, round(w.x0, 2), round(w.top, 2) + 10000.0 * i, round(w.h, 3)]
                             for w in words]   # pages offset so words on different pages never pair
            for tag in tags_from_words(words, parser, path.name, i, method="pdf-text"):
                key = normalize_key(tag.tag_number)
                if key in seen:
                    continue
                seen.add(key)
                result.tags.append(tag)
    result.texts = sorted(texts)
    return result
