"""Read a plot plan DXF: route centrelines per network and the positions of tagged items.

Units: DXF coordinates are converted to metres from the $INSUNITS header, unless the route
configuration sets `drawing_unit_m` (needed when $INSUNITS is 0, i.e. unitless).

Locations: every TEXT, MTEXT and block attribute value is indexed by its normalized text, so
any tag named in the route list can be found where it is written on the plot plan. Point
locations can also be supplied in a CSV (tag, x, y in drawing units) and take precedence,
for items that are not labelled on the drawing.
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
    counts: dict[str, int] = {}

    def add(text: str, p: Point | None):
        if p is None:
            return
        text = clean_text(text)
        if not text:
            return
        k = normalize_key(text)
        counts[k] = counts.get(k, 0) + 1
        locations.setdefault(k, (text, Point(p.x * unit_m, p.y * unit_m)))

    for e in msp.query("TEXT MTEXT"):
        add(e.plain_text() if e.dxftype() == "MTEXT" else e.dxf.text, _text_point(e))
    for ins in msp.query("INSERT"):
        for att in ins.attribs:
            add(att.dxf.text, Point(ins.dxf.insert.x, ins.dxf.insert.y))

    if locations_csv:
        with open(locations_csv, newline="", encoding="utf-8-sig") as f:
            for row in csv.DictReader(f):
                k = normalize_key(row["tag"])
                locations[k] = (row["tag"], Point(float(row["x"]) * unit_m, float(row["y"]) * unit_m))
                counts[k] = 1

    networks = {n: RouteNetwork(n, ls, config.snap_tolerance_m) for n, ls in lines.items()}
    return PlotPlan(unit_m=unit_m, networks=networks, locations=locations,
                    duplicates={k: c for k, c in counts.items() if c > 1})
