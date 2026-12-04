"""Read a plot plan DXF: route centrelines per network and the positions of tagged items.

Units: DXF coordinates are converted to metres from the $INSUNITS header, unless the route
configuration sets `drawing_unit_m` (needed when $INSUNITS is 0, i.e. unitless).

Locations: every TEXT, MTEXT and block attribute value is indexed by its normalized text, so
any tag named in the route list can be found where it is written on the plot plan. Text is
searched in this order, first hit wins:
  1. model space text and block attributes;
  2. text and attributes inside blocks, including nested blocks (transformed to model space);
  3. paper space text that lies inside a viewport, mapped through that viewport to model
     space (tags are often written on the sheet layout, not in the model);
Point locations can also be supplied in a CSV (tag, x, y in drawing units) and override all
of the above, for items that are not labelled on the drawing. The source of every location is
recorded so the reviewer can see which tags came from paper space.
"""

from __future__ import annotations

import csv
import fnmatch
from dataclasses import dataclass
from pathlib import Path

import ezdxf
from shapely.geometry import LineString, Point

from .conventions import clean_text
from .normalize import normalize_key
from .routes import RouteConfig, RouteNetwork

# DXF $INSUNITS code -> metres per unit
_INSUNITS_M = {1: 0.0254, 2: 0.3048, 4: 0.001, 5: 0.01, 6: 1.0, 7: 1000.0}


@dataclass
class PlotPlan:
    unit_m: float
    networks: dict[str, RouteNetwork]
    locations: dict[str, tuple[str, Point]]   # key -> (text as written, point in metres)
    duplicates: dict[str, int]                # key -> times the text appears (ambiguous ends)
    sources: dict[str, str] | None = None     # key -> model | block | paper | csv

    def source_counts(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for v in (self.sources or {}).values():
            out[v] = out.get(v, 0) + 1
        return out

    def locate(self, tag: str) -> Point | None:
        hit = self.locations.get(normalize_key(tag))
        return hit[1] if hit else None


def _layer_match(layer: str, patterns: list[str]) -> bool:
    return any(fnmatch.fnmatchcase(layer.upper(), p.upper()) for p in patterns)


def _lines_of(e, s: float) -> list[LineString]:
    t = e.dxftype()
    if t == "LINE":
        a, b = e.dxf.start, e.dxf.end
        return [LineString([(a.x * s, a.y * s), (b.x * s, b.y * s)])]
    if t == "LWPOLYLINE":
        pts = [(x * s, y * s) for x, y in e.get_points("xy")]
        if e.closed and pts:
            pts.append(pts[0])
        return [LineString(pts)] if len(pts) >= 2 else []
    if t == "POLYLINE":
        pts = [(v.dxf.location.x * s, v.dxf.location.y * s) for v in e.vertices]
        if e.is_closed and pts:
            pts.append(pts[0])
        return [LineString(pts)] if len(pts) >= 2 else []
    return []


def _text_point(e) -> Point | None:
    t = e.dxftype()
    try:
        if t == "MTEXT":
            p = e.dxf.insert
        elif (e.dxf.get("halign", 0) or e.dxf.get("valign", 0)) and e.dxf.hasattr("align_point"):
            p = e.dxf.align_point
        else:
            p = e.dxf.insert
        return Point(p.x, p.y)
    except Exception:
        return None


def load_plot_plan(path: str | Path, config: RouteConfig, locations_csv: str | Path | None = None) -> PlotPlan:
    doc = ezdxf.readfile(path)
    msp = doc.modelspace()
    unit_m = config.drawing_unit_m or _INSUNITS_M.get(doc.header.get("$INSUNITS", 0))
    if not unit_m:
        raise ValueError("Drawing units unknown ($INSUNITS is 0). Set drawing_unit_m in the route configuration.")

    lines: dict[str, list[LineString]] = {n: [] for n in config.networks}
    for e in msp.query("LINE LWPOLYLINE POLYLINE"):
        for name, cfg in config.networks.items():
            if _layer_match(e.dxf.layer, cfg.layers):
                lines[name].extend(_lines_of(e, unit_m))

    locations: dict[str, tuple[str, Point]] = {}
    sources: dict[str, str] = {}
    counts: dict[str, dict[str, int]] = {}    # source -> key -> occurrences

    def add(text: str, p: Point | None, source: str):
        if p is None or not text:
            return
        text = clean_text(text)
        if not text:
            return
        k = normalize_key(text)
        c = counts.setdefault(source, {})
        c[k] = c.get(k, 0) + 1
        if k not in locations:
            locations[k] = (text, Point(p.x * unit_m, p.y * unit_m))
            sources[k] = source

    def text_of(e) -> str:
        return e.plain_text() if e.dxftype() == "MTEXT" else e.dxf.text

    # 1. model space
    for e in msp.query("TEXT MTEXT"):
        add(text_of(e), _text_point(e), "model")
    for ins in msp.query("INSERT"):
        for att in ins.attribs:
            add(att.dxf.text, Point(ins.dxf.insert.x, ins.dxf.insert.y), "model")

    # 2. inside blocks (nested), already transformed to model space by ezdxf
    def walk(ins, depth: int):
        if depth > 4:
            return
        try:
            parts = list(ins.virtual_entities())
        except Exception:
            return
        for v in parts:
            t = v.dxftype()
            if t in ("TEXT", "MTEXT"):
                add(text_of(v), _text_point(v), "block")
            elif t == "INSERT":
                for att in v.attribs:
                    add(att.dxf.text, Point(v.dxf.insert.x, v.dxf.insert.y), "block")
                walk(v, depth + 1)
    for ins in msp.query("INSERT"):
        walk(ins, 0)

    # 3. paper space text inside a viewport, mapped to model space
    for layout in doc.layouts:
        if layout.is_modelspace:
            continue
        vps = []
        for vp in layout.query("VIEWPORT"):
            if vp.dxf.get("id", 2) == 1 or vp.dxf.get("height", 0) <= 0:
                continue                          # id 1 is the sheet itself, not a model window
            try:
                inv = vp.get_transformation_matrix().copy()
                inv.inverse()
            except Exception:
                continue
            c, w, h = vp.dxf.center, vp.dxf.width / 2, vp.dxf.height / 2
            vps.append((c.x - w, c.y - h, c.x + w, c.y + h, inv))
        if not vps:
            continue
        for e in layout.query("TEXT MTEXT"):
            p = _text_point(e)
            if p is None:
                continue
            for x0, y0, x1, y1, inv in vps:
                if x0 <= p.x <= x1 and y0 <= p.y <= y1:
                    m = inv.transform((p.x, p.y, 0))
                    add(text_of(e), Point(m.x, m.y), "paper")
                    break

    if locations_csv:
        with open(locations_csv, newline="", encoding="utf-8-sig") as f:
            for row in csv.DictReader(f):
                k = normalize_key(row["tag"])
                locations[k] = (row["tag"], Point(float(row["x"]) * unit_m, float(row["y"]) * unit_m))
                sources[k] = "csv"
                for c in counts.values():
                    c.pop(k, None)

    networks = {n: RouteNetwork(n, ls, config.snap_tolerance_m) for n, ls in lines.items()}
    # a tag is ambiguous if written more than once in the source its location came from
    dups = {k: counts[src][k] for k, src in sources.items()
            if src in counts and counts[src].get(k, 0) > 1}
    return PlotPlan(unit_m=unit_m, networks=networks, locations=locations,
                    duplicates=dups, sources=sources)
