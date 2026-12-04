"""Route length measurement on a plot plan network (pipe rack, cable trench, cable tray).

Method, stated so an estimator can audit it:
  1. Centrelines of the route network are taken from named CAD layers, in metres.
  2. Lines are split where they cross or tee, so a branch joining mid-span is connected.
  3. Gaps between line ends and other lines up to `snap_tolerance_m` are bridged with a short
     connector (CAD lines often stop a few centimetres short). Every bridge is reported.
  4. Each route end (equipment, consumer, substation) is joined to the nearest point on the
     network. That off-network run is reported separately as a branch; branches longer than
     `max_branch_m` are flagged because the end is probably not served by that network.
  5. Route length = shortest path along the network between the two joining points.
  6. Quantity = (network length + both branches + vertical allowance per end
                 + termination allowance per end) x (1 + wastage) x number of runs.

Limits: no tray/trench fill or segregation check (model segregation as separate networks, e.g.
LV, HV and instrument trenches on separate layers); shortest path is assumed to be the routing
engineer's choice; equipment location is the tag text or block insertion point, not the nozzle
or terminal box.
"""

from __future__ import annotations

import csv
import json
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

import networkx as nx
from shapely.geometry import LineString, MultiLineString, Point
from shapely.ops import nearest_points, unary_union
from shapely.strtree import STRtree


# ---------------------------------------------------------------- configuration

@dataclass
class NetworkConfig:
    layers: list[str]                     # layer name patterns, case-insensitive, * wildcard
    vertical_m_per_end: float = 0.0       # rise/drop from network to equipment, each end
    termination_m_per_end: float = 0.0    # gland/termination or tie-in allowance, each end
    wastage_pct: float = 0.0              # applied to the whole route length
    max_branch_m: float = 50.0            # longer off-network run is flagged


@dataclass
class RouteConfig:
    networks: dict[str, NetworkConfig]
    drawing_unit_m: float | None = None   # None: read from DXF $INSUNITS
    snap_tolerance_m: float = 0.5

    @classmethod
    def load(cls, path: str | Path) -> "RouteConfig":
        d = json.loads(Path(path).read_text(encoding="utf-8"))
        nets = {k: NetworkConfig(**v) for k, v in d["networks"].items()}
        return cls(networks=nets, drawing_unit_m=d.get("drawing_unit_m"),
                   snap_tolerance_m=d.get("snap_tolerance_m", 0.5))


# ---------------------------------------------------------------- network

@dataclass
class Bridge:
    at: tuple[float, float]
    length_m: float


@dataclass
class Diagnostics:
    network: str
    total_length_m: float
    segments: int
    components: int
    dead_ends: int
    bridges: list[Bridge] = field(default_factory=list)
    part_gaps_m: list[float] = field(default_factory=list)   # per part: distance to nearest other part


def _key(x: float, y: float) -> tuple[float, float]:
    return (round(x, 3), round(y, 3))      # millimetre grid in metres


class RouteNetwork:
    """A noded network of centrelines with route ends attached on demand."""

    def __init__(self, name: str, lines: list[LineString], snap_tolerance_m: float):
        self.name = name
        self.tol = snap_tolerance_m
        lines = [ln for ln in lines if ln.length > 0]
        self.bridges: list[Bridge] = []
        lines = lines + self._bridges(lines)
        merged = unary_union(lines) if lines else None
        if merged is None or merged.is_empty:
            self.segments: list[LineString] = []
        elif merged.geom_type == "LineString":
            self.segments = [merged]
        else:
            self.segments = [g for g in merged.geoms if g.length > 0]
        self._tree = STRtree(self.segments) if self.segments else None

    def _bridges(self, lines: list[LineString]) -> list[LineString]:
        if len(lines) < 2 or self.tol <= 0:
            return []
        tree = STRtree(lines)
        out: list[LineString] = []
        seen: set[tuple] = set()
        for i, ln in enumerate(lines):
            for end in (Point(ln.coords[0]), Point(ln.coords[-1])):
                best, best_d = None, None
                for j in tree.query(end.buffer(self.tol)):
                    if j == i:
                        continue
                    d = lines[j].distance(end)
                    if d == 0:
                        best = None
                        break                       # already connected
                    if d <= self.tol and (best_d is None or d < best_d):
                        best, best_d = j, d
                if best is not None:
                    p = nearest_points(end, lines[best])[1]
                    k = (_key(end.x, end.y), _key(p.x, p.y))
                    if k in seen or k[::-1] in seen:
                        continue
                    seen.add(k)
                    out.append(LineString([end, p]))
                    self.bridges.append(Bridge(at=(round(end.x, 3), round(end.y, 3)), length_m=round(best_d, 3)))
        return out

    def diagnostics(self) -> Diagnostics:
        g = self._graph([])[0]
        return Diagnostics(
            part_gaps_m=self._part_gaps(g),
            network=self.name,
            total_length_m=round(sum(s.length for s in self.segments), 3),
            segments=len(self.segments),
            components=nx.number_connected_components(g) if g.number_of_nodes() else 0,
            dead_ends=sum(1 for _, d in g.degree() if d == 1),
            bridges=self.bridges,
        )

    def _part_gaps(self, g) -> list[float]:
        """For each separate part, the distance to the nearest other part (sorted). Tells the
        reviewer whether parts are near-misses (raise snap tolerance) or truly separate."""
        comps = list(nx.connected_components(g))
        if len(comps) < 2:
            return []
        geoms = [MultiLineString([[(a[0], a[1]), (b[0], b[1])] for a, b in g.subgraph(c).edges()]) for c in comps]
        tree = STRtree(geoms)
        gaps = []
        for i, geo in enumerate(geoms):
            best = min((geo.distance(geoms[j]) for j in tree.query(geo.buffer(50.0)) if j != i), default=None)
            if best is None:
                best = min(geo.distance(o) for j, o in enumerate(geoms) if j != i)
            gaps.append(round(best, 3))
        return sorted(gaps)

    def _graph(self, points: list[Point]):
        """Graph of the network with each point attached at its nearest network position.
        Returns (graph, attachments) where attachments[i] = (node, branch_length_m)."""
        cuts: dict[int, list[float]] = defaultdict(list)
        attach: list[tuple[int, float, float] | None] = []
        for p in points:
            if self._tree is None:
                attach.append(None)
                continue
            idx = int(self._tree.nearest(p))
            seg = self.segments[idx]
            along = seg.project(p)
            cuts[idx].append(along)
            attach.append((idx, along, seg.distance(p)))

        g = nx.Graph()
        for idx, seg in enumerate(self.segments):
            stops = sorted({0.0, seg.length, *cuts.get(idx, [])})
            for a, b in zip(stops, stops[1:]):
                if b - a <= 1e-9:
                    continue
                pa, pb = seg.interpolate(a), seg.interpolate(b)
                ka, kb = _key(pa.x, pa.y), _key(pb.x, pb.y)
                w = b - a
                if ka == kb:
                    continue
                if not g.has_edge(ka, kb) or g[ka][kb]["weight"] > w:
                    g.add_edge(ka, kb, weight=w)
            for e in (seg.coords[0], seg.coords[-1]):
                g.add_node(_key(*e[:2]))

        out = []
        for a in attach:
            if a is None:
                out.append(None)
                continue
            idx, along, dist = a
            q = self.segments[idx].interpolate(along)
            out.append((_key(q.x, q.y), dist))
        return g, out

    def measure(self, pairs: list[tuple[Point, Point]]) -> list[dict]:
        pts = [p for pair in pairs for p in pair]
        g, att = self._graph(pts)
        results = []
        for i in range(len(pairs)):
            a, b = att[2 * i], att[2 * i + 1]
            if a is None or b is None:
                results.append({"status": "no_network"})
                continue
            try:
                length = nx.shortest_path_length(g, a[0], b[0], weight="weight") if a[0] != b[0] else 0.0
                results.append({"status": "ok", "network_m": length, "branch_from_m": a[1], "branch_to_m": b[1]})
            except nx.NetworkXNoPath:
                results.append({"status": "no_path", "branch_from_m": a[1], "branch_to_m": b[1]})
        return results


# ---------------------------------------------------------------- route list and MTO

@dataclass
class RouteRequest:
    route_id: str
    from_tag: str
    to_tag: str
    network: str
    item_key: str = ""
    runs: int = 1


@dataclass
class RouteResult:
    request: RouteRequest
    status: str                  # ok | no_path | no_network | from_not_found | to_not_found | unknown_network
    network_m: float = 0.0
    branch_from_m: float = 0.0
    branch_to_m: float = 0.0
    allowance_m: float = 0.0
    total_m: float = 0.0
    flags: list[str] = field(default_factory=list)


def read_routes(path: str | Path) -> list[RouteRequest]:
    out = []
    with open(path, newline="", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            if not (row.get("route_id") or "").strip():
                continue
            out.append(RouteRequest(
                route_id=row["route_id"].strip(), from_tag=row["from_tag"].strip(),
                to_tag=row["to_tag"].strip(), network=row["network"].strip(),
                item_key=(row.get("item_key") or "").strip(), runs=int(row.get("runs") or 1),
            ))
    return out


def measure_routes(requests: list[RouteRequest], networks: dict[str, RouteNetwork],
                   configs: dict[str, NetworkConfig], locate) -> list[RouteResult]:
    """locate(tag) -> Point | None"""
    results: list[RouteResult | None] = [None] * len(requests)
    by_net: dict[str, list[int]] = defaultdict(list)
    for i, r in enumerate(requests):
        if r.network not in networks:
            results[i] = RouteResult(r, "unknown_network", flags=[f"network '{r.network}' not configured"])
            continue
        pa, pb = locate(r.from_tag), locate(r.to_tag)
        if pa is None:
            results[i] = RouteResult(r, "from_not_found", flags=[f"{r.from_tag} not found on plot plan"])
            continue
        if pb is None:
            results[i] = RouteResult(r, "to_not_found", flags=[f"{r.to_tag} not found on plot plan"])
            continue
        by_net[r.network].append(i)

    for net, idxs in by_net.items():
        cfg = configs[net]
        pairs = [(locate(requests[i].from_tag), locate(requests[i].to_tag)) for i in idxs]
        for i, m in zip(idxs, networks[net].measure(pairs)):
            r = requests[i]
            res = RouteResult(r, m["status"])
            res.branch_from_m = round(m.get("branch_from_m", 0.0), 3)
            res.branch_to_m = round(m.get("branch_to_m", 0.0), 3)
            for end, d in ((r.from_tag, res.branch_from_m), (r.to_tag, res.branch_to_m)):
                if d > cfg.max_branch_m:
                    res.flags.append(f"{end} is {d:.1f} m from the {net} network (limit {cfg.max_branch_m} m)")
            if m["status"] == "ok":
                res.network_m = round(m["network_m"], 3)
                res.allowance_m = 2 * (cfg.vertical_m_per_end + cfg.termination_m_per_end)
                base = res.network_m + res.branch_from_m + res.branch_to_m + res.allowance_m
                res.total_m = round(base * (1 + cfg.wastage_pct / 100) * r.runs, 2)
            elif m["status"] == "no_path":
                res.flags.append("ends are on disconnected parts of the network")
            results[i] = res
    return [r for r in results if r is not None]


def mto_rows(results: list[RouteResult]) -> list[tuple[str, str, float]]:
    agg: dict[str, float] = defaultdict(float)
    for r in results:
        if r.status == "ok" and r.request.item_key:
            agg[r.request.item_key.upper()] += r.total_m
    return [(k, "m", round(v, 2)) for k, v in sorted(agg.items())]


def write_results_csv(results: list[RouteResult], path: str | Path) -> None:
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["route_id", "from_tag", "to_tag", "network", "item_key", "runs", "status",
                    "network_m", "branch_from_m", "branch_to_m", "allowance_m", "total_m", "flags"])
        for r in results:
            q = r.request
            w.writerow([q.route_id, q.from_tag, q.to_tag, q.network, q.item_key, q.runs, r.status,
                        r.network_m, r.branch_from_m, r.branch_to_m, r.allowance_m, r.total_m, "; ".join(r.flags)])


def write_mto_csv(results: list[RouteResult], path: str | Path) -> None:
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["item_key", "unit", "quantity"])
        w.writerows(mto_rows(results))


def report_md(results: list[RouteResult], diags: list[Diagnostics], configs: dict[str, NetworkConfig]) -> str:
    L = ["# Route measurement", "", "## Networks", "",
         "| Network | Length (m) | Segments | Separate parts | Dead ends | Gaps bridged | Largest gap (m) |",
         "| --- | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for d in diags:
        big = max((b.length_m for b in d.bridges), default=0.0)
        L.append(f"| {d.network} | {d.total_length_m:,.1f} | {d.segments} | {d.components} | {d.dead_ends} | {len(d.bridges)} | {big:.2f} |")
    for d in diags:
        if d.part_gaps_m:
            g = d.part_gaps_m
            def within(x): return sum(1 for v in g if v <= x)
            L += ["", f"{d.network}: {len(g)} parts. Distance from each part to its nearest neighbour: "
                  f"within 0.5 m: {within(0.5)}, 1 m: {within(1)}, 2 m: {within(2)}, 5 m: {within(5)}, "
                  f"more than 5 m: {len(g) - within(5)}. Largest: {g[-1]:,.2f} m. "
                  "If most parts sit within a small distance, raise snap_tolerance_m to that distance and re-run."]
    L += ["", "More than one separate part means routes cannot cross between them: check the drawing for missing links.", "",
          "## Allowances applied", "", "| Network | Vertical per end (m) | Termination per end (m) | Wastage | Branch limit (m) |",
          "| --- | ---: | ---: | ---: | ---: |"]
    for n, c in configs.items():
        L.append(f"| {n} | {c.vertical_m_per_end} | {c.termination_m_per_end} | {c.wastage_pct}% | {c.max_branch_m} |")
    ok = [r for r in results if r.status == "ok"]
    bad = [r for r in results if r.status != "ok" or r.flags]
    L += ["", f"## Routes: {len(ok)} measured of {len(results)}", ""]
    if bad:
        L += ["### Need review", "", "| Route | From | To | Status | Issue |", "| --- | --- | --- | --- | --- |"]
        L += [f"| {r.request.route_id} | {r.request.from_tag} | {r.request.to_tag} | {r.status} | {'; '.join(r.flags)} |" for r in bad]
        L.append("")
    rows = mto_rows(results)
    if rows:
        L += ["## MTO from measured routes", "", "| Item | Unit | Quantity |", "| --- | --- | ---: |"]
        L += [f"| {k} | {u} | {q:,.2f} |" for k, u, q in rows]
        L.append("")
    return "\n".join(L)
