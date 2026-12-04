"""Split a DXF model space into drawing sheets.

Consultants often put several sheets side by side in one DWG (15 in one file on the first
project), and superseded files may hold several issues of the same sheet. Without a split, tags
and symbols from all of them are pooled.

A sheet frame is a large axis-aligned rectangle (closed polyline) or a large block reference
(border / title block), sized like a drawing sheet relative to the text height. Frames inside
another frame (title blocks, boxes) are dropped. Each sheet gets a label: the longest
drawing-number-like text in the bottom-right corner of the frame (the title block).

All coordinates here are y-down (y negated), the same frame as Word and tag boxes.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

MIN_W_H = 100.0      # frame width at least 100 text heights (A3 at 2.5 mm text is 168)
MIN_H_H = 60.0
ASPECT = (1.15, 3.0)  # landscape or portrait sheets, up to long roll formats
_DRAWING_NO = re.compile(r"^[A-Z0-9]{2,}(?:[-_./][A-Z0-9]+){2,}$")


@dataclass
class Frame:
    x0: float
    y0: float
    x1: float
    y1: float

    @property
    def w(self) -> float:
        return self.x1 - self.x0

    @property
    def h(self) -> float:
        return self.y1 - self.y0

    def contains(self, x: float, y: float) -> bool:
        return self.x0 <= x <= self.x1 and self.y0 <= y <= self.y1

    def inside(self, other: "Frame", slack: float = 0.0) -> bool:
        return (self.x0 >= other.x0 - slack and self.x1 <= other.x1 + slack
                and self.y0 >= other.y0 - slack and self.y1 <= other.y1 + slack)


def _rect_from_points(pts) -> Frame | None:
    pts = [(round(x, 6), round(y, 6)) for x, y in pts]
    if len(pts) >= 2 and pts[0] == pts[-1]:
        pts = pts[:-1]
    if len(set(pts)) != 4:
        return None
    xs = sorted({p[0] for p in pts})
    ys = sorted({p[1] for p in pts})
    if len(xs) != 2 or len(ys) != 2:
        return None                       # not axis-aligned
    return Frame(xs[0], -ys[1], xs[1], -ys[0])


def _sheet_like(f: Frame, H: float) -> bool:
    if f.w < MIN_W_H * H and f.h < MIN_W_H * H:
        return False
    if min(f.w, f.h) < MIN_H_H * H:
        return False
    a = max(f.w, f.h) / max(min(f.w, f.h), 1e-9)
    return ASPECT[0] <= a <= ASPECT[1]


def find_frames(doc, msp, H: float) -> list[Frame]:
    cands: list[Frame] = []
    for e in msp.query("LWPOLYLINE"):
        if e.closed or len(e) == 5:
            f = _rect_from_points(e.get_points("xy"))
            if f and _sheet_like(f, H):
                cands.append(f)
    for e in msp.query("POLYLINE"):
        try:
            f = _rect_from_points([(v.dxf.location.x, v.dxf.location.y) for v in e.vertices])
        except Exception:
            f = None
        if f and _sheet_like(f, H):
            cands.append(f)
    try:
        from ezdxf import bbox as ezbbox
        size_cache: dict[str, float] = {}
        for ins in msp.query("INSERT"):
            name = ins.dxf.name
            if name not in size_cache:
                try:
                    ext = ezbbox.extents(doc.blocks[name], fast=True)
                    size_cache[name] = max(ext.size.x, ext.size.y) if ext.has_data else 0.0
                except Exception:
                    size_cache[name] = 0.0
            sc = max(abs(ins.dxf.get("xscale", 1.0) or 1.0), abs(ins.dxf.get("yscale", 1.0) or 1.0))
            if size_cache[name] * sc < MIN_W_H * H:
                continue
            ext = ezbbox.extents([ins], fast=True)
            if not ext.has_data:
                continue
            f = Frame(ext.extmin.x, -ext.extmax.y, ext.extmax.x, -ext.extmin.y)
            if _sheet_like(f, H):
                cands.append(f)
    except Exception:
        pass

    # drop frames inside a bigger frame (title blocks, the inner border line), keep outermost
    cands.sort(key=lambda f: -(f.w * f.h))
    keep: list[Frame] = []
    for f in cands:
        if any(f.inside(k, slack=2 * H) for k in keep):
            continue
        keep.append(f)
    # reading order: rows top to bottom, then left to right
    keep.sort(key=lambda f: (round(f.y0 / max(f.h, 1e-9)), f.x0))
    return keep


def sheet_of(frames: list[Frame], x: float, y: float) -> int:
    """1-based sheet number containing the point, or 0 if outside every frame."""
    for i, f in enumerate(frames, start=1):
        if f.contains(x, y):
            return i
    return 0


def _groups(t: str) -> list[str]:
    return re.findall(r"\d+", t)


def sheet_label(frame: Frame, words, hint: str = "") -> str:
    """Drawing number of the sheet, from the title block corner (bottom-right of the frame).

    Candidates are single tokens with no spaces and at least two number groups, so phrases such
    as "STOP UNLOADING PUMP P-801-31" or "FROM/TO INJECTOR BLOCK UNIT-15" are not taken. The file
    name (`hint`) usually holds the drawing number root (502-019): candidates sharing more of its
    number groups win, then the share of digits, then length."""
    hint_groups = _groups(hint)
    best, best_key = "", None
    for w in words:
        cx, cy = (w.x0 + w.x1) / 2, (w.top + w.bottom) / 2
        if not (frame.contains(cx, cy) and cx >= frame.x0 + 0.55 * frame.w and cy >= frame.y0 + 0.7 * frame.h):
            continue
        t = w.text.strip()
        g = _groups(t)
        if " " in t or len(g) < 2 or not _DRAWING_NO.match(t):
            continue
        shared = 0
        for a, b in zip(hint_groups, g):            # leading number groups shared with the file name
            if a.lstrip("0") != b.lstrip("0"):
                break
            shared += 1
        if not shared:                              # or any shared group anywhere
            shared = 0.5 * len(set(x.lstrip("0") for x in g) & set(x.lstrip("0") for x in hint_groups))
        digits = sum(c.isdigit() for c in t) / len(t)
        key = (shared, len(g), digits, len(t))
        if best_key is None or key > best_key:
            best, best_key = t, key
    return best


GAP_H = 20.0          # fallback split: an empty band at least 20 text heights (50 mm at 2.5 mm text) between sheets


def _split_1d(vals: list[tuple[float, float]], gap: float) -> list[tuple[float, float]]:
    """Merge intervals; return the groups separated by empty gaps of at least `gap`."""
    if not vals:
        return []
    vals = sorted(vals)
    groups = [list(vals[0])]
    for a, b in vals[1:]:
        if a - groups[-1][1] >= gap:
            groups.append([a, b])
        else:
            groups[-1][1] = max(groups[-1][1], b)
    return [(a, b) for a, b in groups]


def frames_by_gaps(words, H: float, boxes=(), min_words: int = 20) -> list[Frame]:
    """Fallback when no border is drawn as one rectangle or block (e.g. four loose lines):
    split the drawing into blocks separated by wide empty bands, first across, then down.
    `boxes` are (x0, top, x1, bottom) of line work, so a sparse area inside one sheet is
    still bridged by its lines and border. Accepted only if every block is sheet-sized and
    holds enough text."""
    boxes = list(boxes)
    gap = GAP_H * H

    def ok(cells) -> bool:
        return all(n >= min_words and max(f.w, f.h) >= MIN_W_H * H for f, n in cells)

    out: list[tuple[Frame, int]] = []
    for x0, x1 in _split_1d([(w.x0, w.x1) for w in words] + [(b[0], b[2]) for b in boxes], gap):
        col = [w for w in words if w.x0 >= x0 - 1e-6 and w.x1 <= x1 + 1e-6]
        if not col:
            continue
        colb = [b for b in boxes if b[0] >= x0 - 1e-6 and b[2] <= x1 + 1e-6]
        cells = []
        for y0, y1 in _split_1d([(w.top, w.bottom) for w in col] + [(b[1], b[3]) for b in colb], gap):
            cell = [w for w in col if w.top >= y0 - 1e-6 and w.bottom <= y1 + 1e-6]
            if not cell:
                continue
            cells.append((Frame(x0, y0, x1, y1), len(cell)))
        if len(cells) > 1 and not ok(cells):
            # a gap inside one sheet (e.g. above the title block): keep the column whole
            cells = [(Frame(x0, min(w.top for w in col), x1, max(w.bottom for w in col)), len(col))]
        out += cells
    if len(out) < 2 or not ok(out):
        return []
    frames = [f for f, _ in out]
    frames.sort(key=lambda f: (round(f.y0 / max(f.h, 1e-9)), f.x0))
    return frames


def title_texts(frame: Frame, words, limit: int = 12) -> list[str]:
    """Short texts in the title block corner (revision letters, dates, numbers), to tell
    issues of the same sheet apart when picking."""
    out = []
    for w in sorted(words, key=lambda w: (w.top, w.x0)):
        cx, cy = (w.x0 + w.x1) / 2, (w.top + w.bottom) / 2
        if frame.contains(cx, cy) and cx >= frame.x0 + 0.55 * frame.w and cy >= frame.y0 + 0.7 * frame.h:
            if w.text not in out:
                out.append(w.text)
        if len(out) >= limit:
            break
    return out
