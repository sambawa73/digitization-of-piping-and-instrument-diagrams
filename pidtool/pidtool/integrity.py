"""Sheet integrity check: is this sheet usable as vector data, or must it go another route?

Tender PDFs often look like drawings but carry no usable vectors: a scan inside a PDF, text
converted to outlines, or lines exploded into thousands of tiny fragments. Measuring routes or
reading tags from such sheets silently under-reports quantities. Every sheet is classified
before extraction, and anything not VECTOR_OK is flagged for the raster path or manual work.
"""

from __future__ import annotations

from enum import Enum
from statistics import median

from .model import SheetIntegrity


class Status(str, Enum):
    VECTOR_OK = "vector_ok"              # usable text and geometry
    RASTER = "raster"                    # scan or image: needs OCR / detector route
    TEXT_AS_OUTLINES = "text_as_outlines"  # geometry present, text not machine-readable
    FRAGMENTED = "fragmented"            # geometry broken into tiny pieces: lengths unreliable
    MIXED = "mixed"                      # vector plus significant embedded images: check manually
    EMPTY = "empty"


# Thresholds are starting values; calibrate on Chemie-Tech tender sheets.
MIN_WORDS = 15
RASTER_IMAGE_COVER = 0.5
MIXED_IMAGE_COVER = 0.15
OUTLINE_MIN_SEGMENTS = 500
FRAGMENT_SHORT_FRACTION = 0.6       # share of segments shorter than SHORT_REL of the diagonal
FRAGMENT_MIN_SEGMENTS = 2000
SHORT_REL = 0.002


def classify(document: str, sheet: int, *, n_words: int, segment_lengths: list[float],
             image_cover: float, diagonal: float) -> SheetIntegrity:
    n_seg = len(segment_lengths)
    short = sum(1 for s in segment_lengths if s < SHORT_REL * diagonal)
    short_frac = short / n_seg if n_seg else 0.0
    metrics = {
        "words": float(n_words),
        "segments": float(n_seg),
        "image_cover": round(image_cover, 3),
        "short_segment_fraction": round(short_frac, 3),
        "median_segment_rel": round(median(segment_lengths) / diagonal, 5) if n_seg and diagonal else 0.0,
    }
    reasons: list[str] = []

    if n_words == 0 and n_seg == 0 and image_cover < 0.01:
        status = Status.EMPTY
        reasons.append("no text, geometry or images")
    elif image_cover >= RASTER_IMAGE_COVER and n_words < MIN_WORDS:
        status = Status.RASTER
        reasons.append(f"image covers {image_cover:.0%} of sheet and only {n_words} text words")
    elif n_words < MIN_WORDS and n_seg >= OUTLINE_MIN_SEGMENTS:
        status = Status.TEXT_AS_OUTLINES
        reasons.append(f"{n_seg} vector segments but only {n_words} text words")
    elif n_seg >= FRAGMENT_MIN_SEGMENTS and short_frac >= FRAGMENT_SHORT_FRACTION:
        status = Status.FRAGMENTED
        reasons.append(f"{short_frac:.0%} of {n_seg} segments are shorter than {SHORT_REL:.1%} of the sheet diagonal")
    elif image_cover >= MIXED_IMAGE_COVER:
        status = Status.MIXED
        reasons.append(f"embedded images cover {image_cover:.0%} of sheet")
    else:
        status = Status.VECTOR_OK

    return SheetIntegrity(document=document, sheet=sheet, status=status.value, reasons=reasons, metrics=metrics)
