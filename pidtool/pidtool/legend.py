"""Read the P&ID legend sheet and type drawing symbols by shape.

The legend names each symbol in words ("GATE VALVE (NORMALLY OPEN)"), but on the first real
project the legend used its own blocks, at a different scale and under different names from the
blocks on the drawings. So a drawing block is typed by comparing its outline with each legend
symbol's outline: both are sampled to points, scaled to a unit box, and compared under the eight
right-angle rotations and mirrors. The nearest legend symbol gives the type, if it is clearly
nearer than any legend symbol of another type.

The output is a valve configuration (symbol_types) for `pidtool valves --config`, with the
evidence for each assignment, so the typing is set by the project's own legend, not by guessing
from block names.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np

from .conventions import clean_text

N_POINTS = 160
ACCEPT_DIST = 0.08        # mean nearest-point distance, unit box; below this the shapes match
EXACT_DIST = 0.002        # same outline as the legend symbol (the drawing uses the legend's symbol)
ACCEPT_MARGIN = 0.75      # best distance must be under 0.75 x the best of any other type
TEXT_RIGHT_H = 25.0       # legend text is looked for up to 25 text heights right of the symbol
TEXT_ROW_H = 1.2          # and within 1.2 text heights of the symbol's centre line


def _points(entities, depth: int = 0) -> list[tuple[float, float]]:
    pts: list[tuple[float, float]] = []
    for e in entities:
        k = e.dxftype()
        try:
            if k == "LINE":
                a, b = e.dxf.start, e.dxf.end
                pts += [(a.x + (b.x - a.x) * t, a.y + (b.y - a.y) * t) for t in np.linspace(0, 1, 12)]
            elif k in ("LWPOLYLINE", "POLYLINE"):
                vs = [(p[0], p[1]) for p in (e.get_points("xy") if k == "LWPOLYLINE"
                                             else [(v.dxf.location.x, v.dxf.location.y) for v in e.vertices])]
                if getattr(e, "closed", False) or (k == "LWPOLYLINE" and e.closed):
                    vs.append(vs[0])
                for a, b in zip(vs, vs[1:]):
                    pts += [(a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t) for t in np.linspace(0, 1, 12)]
            elif k in ("CIRCLE", "ARC"):
                c, r = e.dxf.center, e.dxf.radius
                a0, a1 = (0.0, 360.0) if k == "CIRCLE" else (e.dxf.start_angle, e.dxf.end_angle)
                if a1 < a0:
                    a1 += 360.0
                pts += [(c.x + r * math.cos(math.radians(t)), c.y + r * math.sin(math.radians(t)))
                        for t in np.linspace(a0, a1, 24)]
            elif k == "INSERT" and depth < 3:
                pts += _points(list(e.virtual_entities()), depth + 1)
        except Exception:
            continue
    return pts


def signature(entities) -> np.ndarray | None:
    """Outline points in a unit box centred on 0, resampled to N_POINTS."""
    pts = np.array(_points(entities), dtype=float)
    if len(pts) < 4:
        return None
    lo, hi = pts.min(axis=0), pts.max(axis=0)
    size = float(max(hi - lo))
    if size <= 0:
        return None
    pts = (pts - (lo + hi) / 2) / size
    idx = np.linspace(0, len(pts) - 1, min(N_POINTS, len(pts))).astype(int)
    return pts[idx]


_VARIANTS = [np.array(m, dtype=float) for m in (
    [[1, 0], [0, 1]], [[0, -1], [1, 0]], [[-1, 0], [0, -1]], [[0, 1], [-1, 0]],
    [[-1, 0], [0, 1]], [[1, 0], [0, -1]], [[0, 1], [1, 0]], [[0, -1], [-1, 0]])]


def shape_distance(a: np.ndarray, b: np.ndarray) -> float:
    """Symmetric mean nearest-point distance, best over rotations by 90 degrees and mirrors."""
    best = float("inf")
    for m in _VARIANTS:
        bb = b @ m.T
        d = np.sqrt(((a[:, None, :] - bb[None, :, :]) ** 2).sum(-1))
        best = min(best, (d.min(axis=1).mean() + d.min(axis=0).mean()) / 2)
    return best


@dataclass
class LegendRow:
    block: str
    text: str
    body_type: str


def legend_rows(doc) -> list[tuple[LegendRow, np.ndarray]]:
    """Each symbol on the legend sheet with the words printed to its right."""
    from .valves import type_from_name
    msp = doc.modelspace()
    words = []
    for e in msp.query("TEXT MTEXT"):
        try:
            t = clean_text(e.plain_text() if e.dxftype() == "MTEXT" else e.dxf.text)
            h = float(e.dxf.get("char_height" if e.dxftype() == "MTEXT" else "height", 2.5) or 2.5)
            words.append((t, e.dxf.insert.x, e.dxf.insert.y + h / 2, h))
        except Exception:
            continue
    if not words:
        return []
    H = sorted(w[3] for w in words)[len(words) // 2]
    out, seen = [], set()
    for ins in msp.query("INSERT"):
        p = ins.dxf.insert
        try:
            from ezdxf import bbox as ezbbox
            ext = ezbbox.extents([ins], fast=True)
            cx, cy, x1 = (ext.extmin.x + ext.extmax.x) / 2, (ext.extmin.y + ext.extmax.y) / 2, ext.extmax.x
        except Exception:
            cx, cy, x1 = p.x, p.y, p.x
        row = [w for w in words if 0 <= w[1] - x1 <= TEXT_RIGHT_H * H and abs(w[2] - cy) <= TEXT_ROW_H * H]
        if not row:
            continue
        row.sort(key=lambda w: w[1])
        text = row[0][0]                     # the nearest description only, not the next column
        # non-valve legend rows are kept too (type ""), so an arrow or reducer on the drawings
        # matches its own legend row instead of the nearest valve shape
        t = type_from_name(text.lower()) if re.search(r"valve|strainer|filter", text, re.I) else ""
        sig = signature(list(ins.virtual_entities()))
        if sig is None or (ins.dxf.name, t) in seen:
            continue
        seen.add((ins.dxf.name, t))
        out.append((LegendRow(ins.dxf.name, text, t), sig))
    return out


@dataclass
class Match:
    block: str
    instances: int
    body_type: str
    legend_block: str
    legend_text: str
    distance: float
    next_other: float
    accepted: bool
    reason: str = ""


def match_blocks(legend_doc, drawing_docs, max_size_h: float = 20.0) -> list[Match]:
    rows = legend_rows(legend_doc)
    if not rows:
        return []
    from collections import Counter
    counts: Counter = Counter()
    defs = {}
    for doc in drawing_docs:
        for ins in doc.modelspace().query("INSERT"):
            counts[ins.dxf.name] += 1
            if ins.dxf.name not in defs:
                defs[ins.dxf.name] = doc.blocks.get(ins.dxf.name)
    out = []
    for name, n in counts.most_common():
        blk = defs.get(name)
        if blk is None:
            continue
        sig = signature(list(blk))
        if sig is None:
            continue
        scored = sorted(((shape_distance(sig, s), r) for r, s in rows), key=lambda x: x[0])
        d, r = scored[0]
        other = next((dd for dd, rr in scored if rr.body_type != r.body_type), float("inf"))
        ok, why = True, ""
        from .valves import type_from_name
        named = type_from_name(name)
        exact = d <= EXACT_DIST
        if not r.body_type:
            ok, why = False, f"matches a legend symbol that is not a valve ({r.text})"
        elif d > ACCEPT_DIST:
            ok, why = False, f"shape too different (distance {d:.3f})"
        elif d > ACCEPT_MARGIN * other:
            rr = next(rr for dd, rr in scored if rr.body_type != r.body_type)
            ok, why = False, f"almost as close to {rr.body_type or rr.text} ({other:.3f})"
        elif named and named != r.body_type and not exact:
            # e.g. ball and globe outlines differ only in fill; the block name is kept unless
            # the drawing block is the legend's own symbol (an exact match)
            ok, why = False, f"block name says {named}; shape match not exact"
        out.append(Match(name, n, r.body_type, r.block, r.text, round(d, 4),
                         round(other, 4) if other != float("inf") else -1.0, ok, why))
    return out


def write_config(matches: list[Match], path: str | Path, base: dict | None = None) -> dict:
    cfg = dict(base or {})
    types = dict(cfg.get("symbol_types", {}))
    for m in matches:
        if m.accepted and m.block not in types:
            types[m.block] = m.body_type
    cfg["symbol_types"] = types
    Path(path).write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    return cfg


def report_md(matches: list[Match], legend_rows_found: int) -> str:
    L = ["# Symbol types from the legend sheet", "",
         f"Legend symbols with a description: {legend_rows_found}. "
         f"Drawing blocks typed by shape: {sum(m.accepted for m in matches)} of {len(matches)} compared.", "",
         "| Drawing block | Instances | Type from legend | Legend text | Shape distance | Nearest other type | Used |",
         "| --- | ---: | --- | --- | ---: | ---: | --- |"]
    for m in sorted(matches, key=lambda m: (not m.accepted, -m.instances)):
        if not m.accepted and m.distance > 2 * ACCEPT_DIST:
            continue
        if not m.body_type:
            continue
        L.append(f"| {m.block} | {m.instances} | {m.body_type} | {m.legend_text} | {m.distance:.3f} | "
                 f"{m.next_other:.3f} | {'yes' if m.accepted else 'no: ' + m.reason} |")
    return "\n".join(L) + "\n"
