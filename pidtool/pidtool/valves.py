"""Valve material take-off from P&ID symbols.

Why symbols, not tags: on the first real project there were more valve symbols than hand valve
tags (some valves are drawn untagged), and only the symbol shows the valve body type. So:

  1. Body type comes from the symbol (block) name: Vball -> BALL VALVE, Vfly -> BUTTERFLY ...
     Rules are in NAME_RULES; a project file can add exact names.
  2. Blocks whose names say nothing (A$C24145FDB) are typed from the tags drawn next to them:
     a block that sits next to STR tags is a strainer. Each learned type is reported with its
     evidence so it can be rejected in the project file.
  3. Function comes from the nearest actuated-valve tag: a butterfly body next to an MOV tag is
     an MOV BUTTERFLY VALVE; a body with no such tag is MANUAL. Each actuated tag claims at most
     one body, nearest first.
  4. Tagged special valves with no symbol drawn (relief valves drawn as loose lines) are counted
     from the tag, in a separate group, so nothing silently drops out.

Output rows use the quantity answer key format (item_key, unit, quantity) so `score-qty`
compares them with the project's valve take-off.

Limits: a DXF holding several drawing sheets is split by sheet when the extractor found the
sheet frames (rows then name the sheet); valve size is not yet attached (needs the line each valve sits on); symbols nested inside other
blocks are not counted.
"""

from __future__ import annotations

import csv
import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from .model import ExtractionResult
from .normalize import normalize_key
from .score import tag_prefix

# block name (lower case) -> body type; first match wins
NAME_RULES: list[tuple[str, str]] = [
    (r"knife", "KNIFE GATE VALVE"),
    (r"ball", "BALL VALVE"),
    (r"fly|butterfly|bfv", "BUTTERFLY VALVE"),
    (r"globe", "GLOBE VALVE"),
    (r"gate", "GATE VALVE"),
    (r"check|nrv|non.?return", "CHECK VALVE"),
    (r"plug", "PLUG VALVE"),
    (r"needle", "NEEDLE VALVE"),
    (r"diaphragm", "DIAPHRAGM VALVE"),
    (r"bucket|basket", "STRAINER BASKET"),
    (r"^y$|y.?strainer|y.?type", "STRAINER Y-TYPE"),
    (r"strainer", "STRAINER"),
    (r"filter", "STRAINER"),
    (r"vacuum|pvrv", "PRESSURE VACUUM RELIEF VALVE"),
    (r"emergency.?relief|\berv\b", "EMERGENCY RELIEF VALVE"),
    (r"relief|safety.?valve|\bpsv\b|\bprv\b|\btrv\b", "RELIEF VALVE"),
]

# block names that say the block is something else; never learned as a valve or actuator
NOT_VALVE_NAMES = re.compile(
    r"arrow|blind|spectacle|spade|spacer|reducer|flange|title|border|legend|pump|tank|nozzle|"
    r"scada|bubble|instr|note|revision|north|weld|break|cont|offpage|off.?page|connector", re.I)

# tag prefix -> body type it identifies (used to learn unnamed blocks and for tag-only counts)
PREFIX_BODY: dict[str, str] = {
    "STR": "STRAINER", "NRV": "CHECK VALVE",
    "TRV": "RELIEF VALVE", "PRV": "RELIEF VALVE", "PSV": "RELIEF VALVE", "SRV": "RELIEF VALVE",
    "PVRV": "PRESSURE VACUUM RELIEF VALVE", "ERV": "EMERGENCY RELIEF VALVE",
}
# tag prefixes that give a valve its function (the body type still comes from the symbol)
ACTUATED: set[str] = {"MOV", "XEV", "XV", "SDV", "ESDV", "FCV", "PCV", "LCV", "TCV", "HCV", "BDV", "ROV"}
# control valves are bought by function and data sheet; the drawn body type is not the item
CONTROL: set[str] = {"FCV", "PCV", "LCV", "TCV", "HCV", "FV", "PV", "LV", "TV"}
NO_FUNCTION_TYPES = {"CHECK VALVE", "STRAINER", "STRAINER BASKET", "STRAINER Y-TYPE", "RELIEF VALVE",
                     "PRESSURE VACUUM RELIEF VALVE", "EMERGENCY RELIEF VALVE"}


@dataclass
class ValveConfig:
    symbol_types: dict[str, str] = field(default_factory=dict)  # exact block name -> type ("" = ignore)
    radius_h: float = 12.0          # tag-to-symbol search radius, in text heights
    learn_min_tags: int = 5         # a block needs this many nearby tags to be learned
    learn_min_share: float = 0.7    # and this share of them must have one prefix
    learn_min_coverage: float = 0.5 # and at least this share of the block's instances must have
                                    # such a tag nearby (stops a common block, e.g. a flow arrow
                                    # that happens to sit near some TRV tags, being learned)
    item_map: dict[str, str] = field(default_factory=dict)  # regex on item key -> project item key
                                    # (e.g. {"KNIFE GATE VALVE$": "GATE VALVE"} where the legend
                                    # draws gate valves with a knife-gate block)

    @classmethod
    def load(cls, path: str | Path | None) -> "ValveConfig":
        if not path:
            return cls()
        return cls(**json.loads(Path(path).read_text(encoding="utf-8")))


@dataclass
class Learned:
    block: str
    body_type: str          # body type, or "ACTUATOR (MOV)" etc. for operator blocks
    prefix: str
    tags_near: int
    share: float
    instances: int = 0
    accepted: bool = True
    reason: str = ""


@dataclass
class ValveTakeoff:
    rows: list[tuple[str, str, int]]                # document, item_key, count
    tag_only: list[tuple[str, str, int]]            # document, item_key, count (no symbol drawn)
    type_map: dict[str, tuple[str, str]]            # block -> (type, how: rule | project | learned)
    learned: list[Learned]
    unmapped: Counter                               # block -> count (not a valve as far as known)
    unclaimed_actuated: list[tuple[str, str]]       # document, tag (actuated tag with no body near)
    quality: dict = field(default_factory=dict)     # drawing-set quality signals, see quality_summary
    references: list[tuple[str, str, str]] = field(default_factory=list)  # document, tag, why not counted

    def totals(self) -> list[tuple[str, int]]:
        c: Counter = Counter()
        for _, k, n in self.rows + self.tag_only:
            c[k] += n
        return sorted(c.items())


def type_from_name(name: str) -> str:
    low = name.lower()
    for pat, t in NAME_RULES:
        if re.search(pat, low):
            return t
    return ""


def _tag_points(res: ExtractionResult) -> list[tuple[str, float, float]]:
    out = []
    for t in res.tags:
        if t.source and t.source.bbox:
            x0, y0, x1, y1 = t.source.bbox
            out.append((t.tag_number, (x0 + x1) / 2, (y0 + y1) / 2, t.source.sheet))
    return out


def _doc_namer(res: ExtractionResult):
    """Row label for a sheet: the file name, plus the sheet label when the file holds several."""
    if not res.sheets:
        return lambda sheet: res.document
    labels = {s["index"]: (s.get("label") or f"sheet {s['index']}") for s in res.sheets}
    return lambda sheet: f"{res.document} [{labels.get(sheet, 'outside sheet frames')}]"


def _sym_sheet(res: ExtractionResult, i: int) -> int:
    s = res.symbols[i]
    return int(s[3]) if len(s) > 3 else 1


def _nearest(px: float, py: float, pts: list[tuple[int, float, float]], r: float, taken: set[int] | None = None):
    best, best_d = None, None
    for i, x, y in pts:
        if taken is not None and i in taken:
            continue
        d = ((x - px) ** 2 + (y - py) ** 2) ** 0.5
        if d <= r and (best_d is None or d < best_d):
            best, best_d = i, d
    return best, best_d


def build_type_map(results: list[ExtractionResult], cfg: ValveConfig) -> tuple[dict, list[Learned], Counter]:
    names: Counter = Counter(s[0] for r in results for s in r.symbols)
    type_map: dict[str, tuple[str, str]] = {}
    for n in names:
        if n in cfg.symbol_types:
            type_map[n] = (cfg.symbol_types[n], "project")
        elif type_from_name(n):
            type_map[n] = (type_from_name(n), "rule")

    # learn the rest from the tags drawn next to them
    near: dict[str, Counter] = defaultdict(Counter)
    for res in results:
        H = res.text_height or 1.0
        syms = [(i, s[1], s[2]) for i, s in enumerate(res.symbols) if s[0] not in type_map]
        for tag, x, y, _ in _tag_points(res):
            p = tag_prefix(tag)
            if p not in PREFIX_BODY and p not in ACTUATED:
                continue
            i, _ = _nearest(x, y, syms, cfg.radius_h * H)
            if i is not None:
                near[res.symbols[i][0]][p] += 1
    learned = []
    for block, c in near.items():
        total = sum(c.values())
        prefix, n = c.most_common(1)[0]
        if total < cfg.learn_min_tags or n / total < cfg.learn_min_share:
            continue
        t = PREFIX_BODY.get(prefix) or f"ACTUATOR ({prefix})"
        inst = names[block]
        coverage = n / inst if inst else 0.0
        reason = ""
        if NOT_VALVE_NAMES.search(block):
            reason = "name says it is not a valve"
        elif coverage < cfg.learn_min_coverage:
            reason = f"only {n} of {inst} instances have a {prefix} tag nearby"
        if reason:
            learned.append(Learned(block, t, prefix, total, n / total, inst, False, reason))
            continue
        type_map[block] = (t, "learned")
        learned.append(Learned(block, t, prefix, total, n / total, inst))
    unmapped = Counter({n: c for n, c in names.items() if n not in type_map})
    return type_map, sorted(learned, key=lambda l: -l.tags_near), unmapped


def valve_takeoff(results: list[ExtractionResult], cfg: ValveConfig | None = None) -> ValveTakeoff:
    cfg = cfg or ValveConfig()
    type_map, learned, unmapped = build_type_map(results, cfg)
    rows, tag_only, unclaimed = [], [], []
    with_symbol: set[str] = set()                   # tags matched to a drawn body on some sheet
    pending: list[tuple[str, str, str]] = []        # tag-only candidates: document, item key, tag
    for res in results:
        H = res.text_height or 1.0
        r = cfg.radius_h * H
        name = _doc_namer(res)
        bodies = [(i, s[1], s[2]) for i, s in enumerate(res.symbols)
                  if type_map.get(s[0], ("", ""))[0] and not type_map[s[0]][0].startswith("ACTUATOR")]
        body_ids = {i for i, *_ in bodies}
        func: dict[int, str] = {}
        tags = _tag_points(res)
        # actuated tags claim the nearest free body, closest pairs first
        claims = []
        for tag, x, y, sh in tags:
            p = tag_prefix(tag)
            if p in ACTUATED:
                i, d = _nearest(x, y, bodies, r)
                claims.append((d if d is not None else float("inf"), tag, p, x, y, sh))
        taken: set[int] = set()
        for d, tag, p, x, y, sh in sorted(claims):
            i, _ = _nearest(x, y, bodies, r, taken)
            if i is None:
                unclaimed.append((name(sh), tag))
                key = f"{p} VALVE" if p in CONTROL else f"{p} VALVE (no body symbol found)"
                pending.append((name(sh), key, tag))
                continue
            with_symbol.add(normalize_key(tag))
            taken.add(i)
            func[i] = p
        c: Counter = Counter()
        for i in body_ids:
            t = type_map[res.symbols[i][0]][0]
            f_ = func.get(i, "MANUAL")
            key = t if t in NO_FUNCTION_TYPES else (f"{f_} VALVE" if f_ in CONTROL else f"{f_} {t}")
            c[(name(_sym_sheet(res, i)), key)] += 1
        rows += [(d, k, n) for (d, k), n in sorted(c.items())]
        # special valves tagged but with no symbol of their type nearby (e.g. drawn as loose lines)
        typed = [(i, x, y) for i, x, y in bodies]
        for tag, x, y, sh in tags:
            p = tag_prefix(tag)
            want = PREFIX_BODY.get(p)
            if not want:
                continue
            same = [(i, bx, by) for i, bx, by in typed if type_map[res.symbols[i][0]][0].startswith(want.split()[0])]
            i, _ = _nearest(x, y, same, r)
            if i is None:
                pending.append((name(sh), f"{want} (tag only, no symbol)", tag))
            else:
                with_symbol.add(normalize_key(tag))
    # A tag with no symbol is counted once in the whole set, and not at all if a symbol carries it
    # on another sheet: header and overview sheets list tags of valves drawn elsewhere.
    references, counted = [], set()
    for doc, key, tag in pending:
        k = normalize_key(tag)
        if k in with_symbol:
            references.append((doc, tag, "drawn with a symbol on another sheet"))
        elif k in counted:
            references.append((doc, tag, "already counted from its tag on another sheet"))
        else:
            counted.add(k)
            tag_only.append((doc, key, 1))
    rows, tag_only = _map_items(rows, cfg.item_map), _map_items(tag_only, cfg.item_map)
    return ValveTakeoff(rows, tag_only, type_map, learned, unmapped, unclaimed,
                        quality=quality_summary(results, type_map), references=references)


def _map_items(rows, item_map: dict[str, str]):
    """Rename item keys by the project's map (first matching regex), then merge per document."""
    pats = [(re.compile(k), v) for k, v in item_map.items()]
    merged: Counter = Counter()
    for doc, k, n in rows:
        for pat, v in pats:
            if pat.search(k):
                k = pat.sub(v, k)
                break
        merged[(doc, k)] += n
    return [(d, k, n) for (d, k), n in sorted(merged.items())]


def quality_summary(results: list[ExtractionResult], type_map: dict) -> dict:
    """How far the drawing set supports a symbol-based count. Tender sets vary from fully
    tagged CAD to scans; the report states which case this is before giving numbers."""
    sheets = [i for r in results for i in r.integrity]
    unreadable = ("raster", "empty", "text_as_outlines")
    ok = sum(1 for i in sheets if i.status not in unreadable)
    syms = [s[0] for r in results for s in r.symbols]
    valve_syms = [n for n in syms if type_map.get(n, ("", ""))[0] and not type_map[n][0].startswith("ACTUATOR")]
    named = [n for n in valve_syms if type_map[n][1] in ("rule", "project")]
    valve_tags = sum(1 for r in results for t in r.tags if t.tag_class.value == "valve"
                     or tag_prefix(t.tag_number) in PREFIX_BODY)
    q = {"files": len(results), "sheets": len(sheets), "sheets_vector_ok": ok,
         "valve_symbols": len(valve_syms), "valve_symbols_named": len(named), "valve_tags": valve_tags}
    if not valve_syms:
        q["verdict"] = ("No valve symbols found: drawings are exploded lines, PDF outlines or scans. "
                        "Counts below come from tags only and miss untagged valves.")
    elif valve_tags == 0:
        q["verdict"] = "Valve symbols but no valve tags: body types counted, functions (MOV, XEV) not known."
    elif len(named) < 0.5 * len(valve_syms):
        q["verdict"] = "Most valve symbols are unnamed blocks typed by learning: check the learned table."
    else:
        q["verdict"] = "Valve symbols are named and tagged: symbol-based counts are well supported."
    return q


def write_mto_csv(v: ValveTakeoff, path: str | Path) -> None:
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["item_key", "unit", "quantity"])
        for k, n in v.totals():
            w.writerow([k, "nos", n])


def write_by_document_csv(v: ValveTakeoff, path: str | Path) -> None:
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["document", "item_key", "quantity", "basis"])
        for d, k, n in v.rows:
            w.writerow([d, k, n, "symbol"])
        for d, k, n in v.tag_only:
            w.writerow([d, k, n, "tag only"])


def report_md(v: ValveTakeoff) -> str:
    q = v.quality
    L = ["# Valve take-off from P&ID symbols", ""]
    if q:
        L += ["## Drawing set quality", "",
              f"Drawing files {q['files']}; pages or model spaces {q['sheets']}, of which readable {q['sheets_vector_ok']} "
              "(a DXF split into its drawing sheets counts each sheet; unsplit, it counts once). "
              f"Valve symbols {q['valve_symbols']} ({q['valve_symbols_named']} with a type in the block name); "
              f"valve tags {q['valve_tags']}.", "", f"**{q['verdict']}**", ""]
        if q["sheets_vector_ok"] < q["sheets"]:
            L += [f"{q['sheets'] - q['sheets_vector_ok']} sheet(s) could not be read as vector data and are "
                  "not counted. Get the CAD files, or these need the scan route.", ""]
    L += ["## Totals", "", "| Item | Quantity (nos) | Basis |", "| --- | ---: | --- |"]
    sym = Counter()
    for _, k, n in v.rows:
        sym[k] += n
    tag = Counter()
    for _, k, n in v.tag_only:
        tag[k] += n
    L += [f"| {k} | {n} | symbol |" for k, n in sorted(sym.items())]
    L += [f"| {k} | {n} | tag only |" for k, n in sorted(tag.items())]
    L += ["", "MANUAL = no actuated-valve tag (MOV, XEV, FCV ...) next to the body. 'Tag only' rows are "
          "tagged valves with no matching symbol nearby; check they are not double counted.", "",
          "## Symbol types used", "", "| Block | Type | How |", "| --- | --- | --- |"]
    L += [f"| {b} | {t} | {how} |" for b, (t, how) in sorted(v.type_map.items(), key=lambda x: (x[1][1], x[0]))]
    if v.learned:
        L += ["", "## Learned from nearby tags", "",
              "| Block | Type | Prefix | Tags nearby | Share | Instances | Used | Why not |",
              "| --- | --- | --- | ---: | ---: | ---: | --- | --- |"]
        L += [f"| {l.block} | {l.body_type} | {l.prefix} | {l.tags_near} | {l.share:.0%} | {l.instances} | "
              f"{'yes' if l.accepted else 'no'} | {l.reason} |" for l in v.learned]
        L += ["", "Reject a learned type by adding the block to symbol_types in the valve configuration "
              "with an empty type.", ""]
    if v.unmapped:
        L += ["", "## Blocks not treated as valves (top 25)", "", "| Block | Count |", "| --- | ---: |"]
        L += [f"| {b} | {n} |" for b, n in v.unmapped.most_common(25)]
        L.append("")
    if v.references:
        L += [f"## Tags not counted: the same valve is counted elsewhere ({len(v.references)})", "",
              "| Document | Tag | Why |", "| --- | --- | --- |"]
        L += [f"| {d} | {t} | {w} |" for d, t, w in v.references[:100]] + [""]
    if v.unclaimed_actuated:
        L += [f"## Actuated tags with no body symbol nearby ({len(v.unclaimed_actuated)})", "",
              ", ".join(t for _, t in v.unclaimed_actuated[:50]), ""]
    return "\n".join(L)
