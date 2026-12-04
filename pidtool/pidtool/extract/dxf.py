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


def _segments(layout) -> list[tuple[float, float, float]]:
    """(length, mid x, mid y y-down) of every straight segment."""
    out: list[tuple[float, float, float]] = []
    for e in layout.query("LINE"):
        a, b = e.dxf.start, e.dxf.end
        out.append((math.dist(a, b), (a.x + b.x) / 2, -(a.y + b.y) / 2))
    for e in layout.query("LWPOLYLINE"):
        pts = [p[:2] for p in e.get_points("xy")]
        if e.closed and pts:
            pts.append(pts[0])
        out += [(math.dist(a, b), (a[0] + b[0]) / 2, -(a[1] + b[1]) / 2) for a, b in zip(pts, pts[1:])]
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

    from .sheets import find_frames, frames_by_gaps, sheet_label, sheet_of, title_texts

    hs = sorted(w.h for w in words)
    H = hs[len(hs) // 2] if hs else 1.0
    frames, how = find_frames(doc, msp, H), "frame"
    if len(frames) < 2:
        boxes = []
        for e in msp.query("LINE LWPOLYLINE"):
            pts = [(e.dxf.start.x, e.dxf.start.y), (e.dxf.end.x, e.dxf.end.y)] if e.dxftype() == "LINE" \
                else [p[:2] for p in e.get_points("xy")]
            if pts:
                xs, ys = [p[0] for p in pts], [p[1] for p in pts]
                boxes.append((min(xs), -max(ys), max(xs), -min(ys)))
        frames, how = frames_by_gaps(words, H, boxes), "gap"
    if len(frames) < 2:
        frames, how = [], ""

    def sheet_at(x: float, y: float) -> int:
        return sheet_of(frames, x, y) if frames else 1

    seg = _segments(msp)
    groups: dict[int, list[Word]] = {}
    for w in words:
        groups.setdefault(sheet_at((w.x0 + w.x1) / 2, (w.top + w.bottom) / 2), []).append(w)
    # Integrity per sheet. A model space with several sheets says nothing about one sheet's
    # size, so the short-segment test uses the frame diagonal, capped at 400 text heights
    # (A1 at 2.5 mm text is about 1,000 mm, i.e. 400 heights).
    sheet_ids = list(range(1, len(frames) + 1)) if frames else [1]
    seg_by: dict[int, list[float]] = {}
    for L, x, y in seg:
        seg_by.setdefault(sheet_at(x, y), []).append(L)
    for i in sheet_ids:
        if frames:
            f = frames[i - 1]
            diag = math.hypot(f.w, f.h)
        else:
            pts = [p for e in msp.query("LINE") for p in (e.dxf.start, e.dxf.end)]
            diag = math.hypot(max(p.x for p in pts) - min(p.x for p in pts),
                              max(p.y for p in pts) - min(p.y for p in pts)) if pts else 1.0
        diag = min(diag or 1.0, 400.0 * H) if hs else (diag or 1.0)
        result.integrity.append(classify(path.name, i, n_words=len(groups.get(i, [])),
                                         segment_lengths=seg_by.get(i, []), image_cover=0.0, diagonal=diag))

    # attribute tags take the sheet of their insertion point
    tags: dict[tuple[int, str], Tag] = {}
    for key, t in attrib_tags.items():
        x0, y0, *_ = t.source.bbox
        t.source.sheet = sheet_at(x0, y0)
        tags[(t.source.sheet, key)] = t
    # text tags are built per sheet, so bubble rows never join across sheets
    for i, ws in sorted(groups.items()):
        for t in tags_from_words(ws, parser, path.name, i, method="dxf-text"):
            tags.setdefault((i, normalize_key(t.tag_number)), t)
    result.tags = list(tags.values())
    _attach_symbol_evidence(doc, msp, words, result.tags, result)
    result.symbol_counts = dict(sorted(blocks.items()))
    result.texts = sorted({w.text for w in words})
    if frames:
        for s_ in result.symbols:
            s_.append(sheet_at(s_[1], s_[2]))
        for i, f in enumerate(frames, start=1):
            ws = groups.get(i, [])
            result.sheets.append({
                "index": i, "label": sheet_label(f, ws, path.stem), "method": how,
                "bbox": [round(f.x0, 2), round(f.y0, 2), round(f.x1, 2), round(f.y1, 2)],
                "n_words": len(ws), "n_symbols": sum(1 for s_ in result.symbols if s_[3] == i),
                "n_tags": sum(1 for t in result.tags if t.source and t.source.sheet == i),
                "title_texts": title_texts(f, ws),
            })
        result.words = [[w.text, round(w.x0, 2), round(w.top, 2), round(w.h, 3),
                         sheet_at((w.x0 + w.x1) / 2, (w.top + w.bottom) / 2)] for w in words]
    else:
        result.words = [[w.text, round(w.x0, 2), round(w.top, 2), round(w.h, 3)] for w in words]
    return result


# ---------------------------------------------------------------- symbol evidence

SYMBOL_RADIUS_H = 6.0     # search radius, in text heights, from tag centre to symbol insertion point
SYMBOL_MAX_SIZE_H = 20.0  # blocks larger than this (title blocks, borders, legends) are not symbols


def _attach_symbol_evidence(doc, msp, words: list[Word], tags: list[Tag], result=None) -> None:
    """Record, for each tag, the nearest drawn symbol (block insert) and its distance.

    A tag with a symbol beside it is supported by the drawing itself; a tag with none is
    either a note, a reference or a misread. This lets the tool check its own output where
    no answer key exists (for example hand valves). Attributes written:
      symbol      block name of the nearest symbol within the radius, or "" if none
      symbol_dist distance in text heights, or "" if none
    """
    from shapely.geometry import Point
    from shapely.strtree import STRtree
    try:
        from ezdxf import bbox as ezbbox
    except Exception:
        ezbbox = None

    heights = sorted(w.h for w in words) if words else []
    if not heights:
        return
    H = heights[len(heights) // 2]
    if result is not None:
        result.text_height = round(H, 4)

    size_cache: dict[str, float] = {}

    def block_size(name: str) -> float:
        if name not in size_cache:
            size = 0.0
            if ezbbox is not None:
                try:
                    ext = ezbbox.extents(doc.blocks[name], fast=True)
                    if ext.has_data:
                        size = max(ext.size.x, ext.size.y)
                except Exception:
                    size = 0.0
            size_cache[name] = size
        return size_cache[name]

    pts, names = [], []
    for ins in msp.query("INSERT"):
        sx = abs(ins.dxf.get("xscale", 1.0) or 1.0)
        sy = abs(ins.dxf.get("yscale", 1.0) or 1.0)
        if block_size(ins.dxf.name) * max(sx, sy) > SYMBOL_MAX_SIZE_H * H:
            continue
        p = ins.dxf.insert
        pts.append(Point(p.x, -p.y))      # same y-down frame as words and tag boxes
        names.append(ins.dxf.name)
    if result is not None:
        result.symbols = [[n, round(p.x, 2), round(p.y, 2)] for n, p in zip(names, pts)]
    if not pts:
        for t in tags:
            t.attributes.update(symbol="", symbol_dist="")
        return
    tree = STRtree(pts)
    r = SYMBOL_RADIUS_H * H
    for t in tags:
        if t.source is None or t.source.bbox is None:
            continue
        x0, y0, x1, y1 = t.source.bbox
        c = Point((x0 + x1) / 2, (y0 + y1) / 2)
        best, best_d = None, None
        for i in tree.query(c.buffer(r)):
            d = c.distance(pts[int(i)])
            if d <= r and (best_d is None or d < best_d):
                best, best_d = int(i), d
        if best is None:
            t.attributes.update(symbol="", symbol_dist="")
        else:
            t.attributes.update(symbol=names[best], symbol_dist=f"{best_d / H:.1f}")
