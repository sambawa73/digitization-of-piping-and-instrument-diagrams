"""Extract tags, symbol counts and geometry metrics from DXF drawings (ezdxf, MIT).

DWG files must first be converted to DXF (e.g. ODA File Converter, free download, or the
CAD system's own export). In native CAD, symbols are usually block references (INSERT), so
symbol counts come straight from block names, which is more reliable than any image detector.
"""

from __future__ import annotations

import math
from collections import Counter
from pathlib import Path

import ezdxf

from ..conventions import clean_text
from ..integrity import classify
from ..model import ExtractionResult, SourceRef, Tag
from ..normalize import TagParser, normalize_key
from .text_candidates import Word, tags_from_words

_TEXT_TYPES = ("TEXT", "MTEXT", "ATTRIB")


def _text_of(e) -> str:
    if e.dxftype() == "MTEXT":
        return e.plain_text()
    return e.dxf.text


def _word(e) -> Word | None:
    kind = e.dxftype()
    try:
        text = clean_text(_text_of(e))
        if kind == "MTEXT":
            ins = e.dxf.insert
            h = float(e.dxf.get("char_height", 2.5) or 2.5)
            halign, valign = 0, 3            # MTEXT insert is the top-left corner (attachment 1)
        else:                                # TEXT / ATTRIB
            halign = e.dxf.get("halign", 0)
            valign = e.dxf.get("valign", 0)
            # Aligned text is placed by align_point; left/baseline text by insert.
            ins = e.dxf.align_point if (halign or valign) and e.dxf.hasattr("align_point") else e.dxf.insert
            h = float(e.dxf.get("height", 2.5) or 2.5)
    except Exception:
        return None
    if not text:
        return None
    width = 0.6 * h * len(text)          # approximate; DXF stores no glyph extents
    x0 = ins.x
    if halign in (1, 4):                 # centre / middle
        x0 = ins.x - width / 2
    elif halign == 2:                    # right
        x0 = ins.x - width
    # Baseline y of the text, from the vertical alignment of the reference point.
    if kind == "MTEXT":
        base = ins.y - h
    elif valign == 2 or halign == 4:     # middle
        base = ins.y - h / 2
    elif valign == 3:                    # top
        base = ins.y - h
    else:                                # baseline / bottom
        base = ins.y
    # Flip y so larger y is lower on the sheet, matching the PDF convention.
    top = -(base + h)
    return Word(text, x0, top, x0 + width, top + h)


def _segments(layout) -> list[float]:
    out: list[float] = []
    for e in layout.query("LINE"):
        out.append(math.dist(e.dxf.start, e.dxf.end))
    for e in layout.query("LWPOLYLINE"):
        pts = [p[:2] for p in e.get_points("xy")]
        if e.closed and pts:
            pts.append(pts[0])
        out += [math.dist(a, b) for a, b in zip(pts, pts[1:])]
    return out


def extract_dxf(path: str | Path, parser: TagParser | None = None) -> ExtractionResult:
    path = Path(path)
    parser = parser or TagParser()
    doc = ezdxf.readfile(path)
    msp = doc.modelspace()
    result = ExtractionResult(document=path.name)

    words: list[Word] = []
    blocks: Counter[str] = Counter()
    attrib_tags: dict[str, Tag] = {}

    for e in msp.query(" ".join(_TEXT_TYPES[:2])):
        w = _word(e)
        if w:
            words.append(w)

    for ins in msp.query("INSERT"):
        blocks[ins.dxf.name] += 1
        for att in ins.attribs:
            raw = clean_text(att.dxf.text)
            parsed = parser.parse(raw)
            if parsed:
                key = normalize_key(parsed.tag_number)
                if key not in attrib_tags:
                    attrib_tags[key] = Tag(
                        tag_number=parsed.tag_number, tag_class=parsed.tag_class, raw_text=raw,
                        attributes={**parsed.attributes, "block": ins.dxf.name, "attrib": att.dxf.tag},
                        source=SourceRef(document=path.name, sheet=1,
                                         bbox=(ins.dxf.insert.x, -ins.dxf.insert.y, ins.dxf.insert.x, -ins.dxf.insert.y),
                                         method="dxf-attrib"),
                    )
            else:
                w = _word(att)
                if w:
                    words.append(w)
        # Plain text drawn inside the block (common for bubble letters without attributes).
        if not ins.attribs:
            try:
                for ve in ins.virtual_entities():
                    if ve.dxftype() in ("TEXT", "MTEXT"):
                        w = _word(ve)
                        if w:
                            words.append(w)
            except Exception:
                pass

    seg = _segments(msp)
    ext = [*(p for e in msp.query("LINE") for p in (e.dxf.start, e.dxf.end))]
    if ext:
        xs, ys = [p.x for p in ext], [p.y for p in ext]
        diag = math.hypot(max(xs) - min(xs), max(ys) - min(ys)) or 1.0
    else:
        diag = 1.0
    result.integrity.append(classify(path.name, 1, n_words=len(words), segment_lengths=seg,
                                     image_cover=0.0, diagonal=diag))

    tags = dict(attrib_tags)
    for t in tags_from_words(words, parser, path.name, 1, method="dxf-text"):
        tags.setdefault(normalize_key(t.tag_number), t)
    result.tags = list(tags.values())
    result.symbol_counts = dict(sorted(blocks.items()))
    return result
