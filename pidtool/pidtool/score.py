"""Score extracted results against an answer key (final instrument index, line list, MTO).

Two kinds of comparison:

1. Tag lists (instruments, valves, equipment, lines): set match on a normalized key.
   Reports precision, recall and F1 per tag class, plus the exact missed and extra tags.
2. Quantities (MTO lines, cable lengths): per item key and unit, deviation against the
   answer key with a tolerance. Under-estimates are flagged separately because, at bid
   stage, under-stated quantity goes straight into an under-priced bid.

Input files are CSV so estimators can prepare answer keys in Excel.
  Tag file columns:      tag_number[, tag_class]
  Quantity file columns: item_key, unit, quantity
"""

from __future__ import annotations

import csv
import re
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from .model import ExtractionResult
from .normalize import TagParser, normalize_key


# ---------------------------------------------------------------- tag scoring

@dataclass
class ClassScore:
    tag_class: str
    truth: int
    predicted: int
    matched: int
    missed: list[str] = field(default_factory=list)
    extra: list[str] = field(default_factory=list)
    out_of_scope: list[str] = field(default_factory=list)   # tag types the key does not cover
    differs: list[tuple[str, str]] = field(default_factory=list)  # (key tag, drawing tag): same line, size/spec differ

    @property
    def precision(self) -> float:
        return self.matched / self.predicted if self.predicted else 0.0

    @property
    def recall(self) -> float:
        return self.matched / self.truth if self.truth else 0.0

    @property
    def f1(self) -> float:
        p, r = self.precision, self.recall
        return 2 * p * r / (p + r) if (p + r) else 0.0


@dataclass
class TagScore:
    by_class: dict[str, ClassScore]
    overall: ClassScore
    class_mismatches: list[tuple[str, str, str]]  # tag, truth class, predicted class
    line_differs: list[tuple[str, str]] = field(default_factory=list)
    miss_causes: dict[str, str] = field(default_factory=dict)   # missed tag -> not_on_drawing | on_drawing


def read_tag_csv(path: str | Path, parser: TagParser | None = None) -> dict[str, tuple[str, str]]:
    """Return {key: (display tag, class)}. Missing class is inferred from the tag pattern."""
    parser = parser or TagParser()
    out: dict[str, tuple[str, str]] = {}
    with open(path, newline="", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            raw = (row.get("tag_number") or "").strip()
            if not raw:
                continue
            cls = (row.get("tag_class") or "").strip().lower()
            if not cls:
                parsed = parser.parse(raw)
                cls = parsed.tag_class.value if parsed else "unknown"
            out[normalize_key(raw)] = (raw, cls)
    return out


def tags_from_result(result: ExtractionResult) -> dict[str, tuple[str, str]]:
    out: dict[str, tuple[str, str]] = {}
    for t in result.tags:
        out.setdefault(normalize_key(t.tag_number), (t.tag_number, t.tag_class.value))
    return out


def load_predicted_tags(path: str | Path) -> dict[str, tuple[str, str]]:
    p = Path(path)
    if p.suffix.lower() == ".json":
        return tags_from_result(ExtractionResult.load(p))
    return read_tag_csv(p)


def load_predicted_many(paths: list[str | Path]) -> tuple[dict[str, tuple[str, str]], list[list[list]]]:
    """Tags from several extraction files (JSON or CSV), plus the positioned words each JSON
    file recorded (one list per document), for diagnosing misses."""
    tags: dict[str, tuple[str, str]] = {}
    docs: list[list[list]] = []
    for path in paths:
        p = Path(path)
        if p.suffix.lower() == ".json":
            res = ExtractionResult.load(p)
            for k, v in tags_from_result(res).items():
                tags.setdefault(k, v)
            if res.words:
                docs.append(res.words)
            elif res.texts:                      # older JSON: text only, no positions
                docs.append([[t, 0.0, 0.0, 0.0] for t in res.texts])
        else:
            for k, v in read_tag_csv(p).items():
                tags.setdefault(k, v)
    return tags, docs


def _digits(s: str) -> str:
    return "".join(re.findall(r"\d+", s))


def core_digits(tag: str, tag_class: str) -> str:
    """Loop or line number digits that must appear somewhere on the drawing if the tag is drawn:
    PT-300-09-08 -> 30009 (suffix dropped, it is often a separate bubble row);
    L-940-08-4"-A3A -> 94008; equipment keeps all digits: TK-100-05 -> 10005."""
    if tag_class == "line":
        b = line_base(tag)
        return _digits(b) if b else _digits(tag)
    if tag_class == "equipment":
        return _digits(tag)                 # P-930-10: all digits, so P-930-01 does not count
    groups = re.findall(r"\d+", tag)
    return "".join(groups[:-1]) if len(groups) >= 2 else "".join(groups)


def classify_misses(s: "TagScore", truth: dict[str, tuple[str, str]], docs) -> None:
    """For each missed tag, decide whether the drawings show it.

    Lines: the line number digits appear in some drawing text.
    Other tags: the function letters, the loop digits and the final suffix must appear
    together, either in one text (PT-30009-08) or as bubble rows near each other (PT / 30009 /
    08, or 01/02 for a shared bubble). Digits alone are not enough: "30004" inside the pump
    label P-300-04 does not show TE-300-04-03, and HZS / 81100 / 01 does not show
    HZS-811-00-02.

    not_on_drawing = the drawings do not show the tag (key or document gap, not a tool miss);
    on_drawing = the tool missed it or the drawing numbers it differently.
    `docs` is a list of documents, each a list of [text, x0, top, height] words. A plain list
    of strings is also accepted (no positions: single-text rule only)."""
    if not docs:
        return
    if isinstance(docs[0], str):
        docs = [[[t, 0.0, 0.0, 0.0] for t in docs]]
    prepared = []
    for words in docs:
        norm = [(normalize_key(w[0]), _digits(w[0]), float(w[1]), float(w[2]), float(w[3])) for w in words]
        prepared.append(norm)
    cls_of = {v[0]: v[1] for v in truth.values()}

    def shown(tag: str) -> bool:
        cls = cls_of.get(tag, "")
        core = core_digits(tag, cls)
        if not core:
            return True                       # cannot judge: count against the tool
        if cls == "line":
            return any(core in d for doc in prepared for _, d, *_ in doc)
        prefix = tag_prefix(tag)
        if not prefix:
            return any(core in d for doc in prepared for _, d, *_ in doc)
        groups = re.findall(r"\d+", tag)
        suffix = groups[-1] if cls != "equipment" and len(groups) >= 2 else ""
        together = prefix + core + suffix
        for doc in prepared:
            if any(together in n for n, *_ in doc):
                return True
            letters = [w for w in doc if w[0] == prefix]
            if not letters:
                continue
            holders = [w for w in doc if core in w[1]]
            for _, _, x, y, h in letters:
                r = 3.0 * max(h, 1e-6)
                near = [w for w in holders if abs(w[2] - x) <= r and abs(w[3] - y) <= r]
                if not near:
                    continue
                if not suffix:
                    return True
                # the suffix must be there too: in the loop text itself or as its own row
                if any((core + suffix) in w[1] for w in near):
                    return True
                rows = [w for w in doc if abs(w[2] - x) <= r and abs(w[3] - y) <= 1.5 * r]
                for w in rows:
                    parts = re.findall(r"\d+", w[0]) if "/" in w[0] else [w[1]]
                    if suffix in parts:
                        return True
        return False

    for tag in s.overall.missed:
        s.miss_causes[tag] = "on_drawing" if shown(tag) else "not_on_drawing"


_PREFIX = re.compile(r"^[A-Z]+")


def tag_prefix(tag: str) -> str:
    m = _PREFIX.match(tag.upper())
    return m.group(0) if m else ""


_SIZE = re.compile(r'\d+(?:\.\d+)?(?:-\d/\d)?"')


def line_base(tag: str) -> str | None:
    """Line identity without size and spec: L-800-19-2"-(H-3) -> L800 19, 6"-P-1001-A1A -> P1001.
    None if the tag has no size token."""
    t = tag.upper()
    m = _SIZE.search(t)
    if not m:
        return None
    if m.start() > 0:
        base = t[:m.start()]
    else:
        rest = t[m.end():].strip("-").split("-")
        base = "-".join(rest[:-1]) if len(rest) > 1 else ""
    k = normalize_key(base)
    return k or None


def _pair_line_differs(truth, pred, t_keys: set[str], p_keys: set[str]) -> list[tuple[str, str]]:
    """Unmatched key lines and unmatched drawing lines with the same base number."""
    by_base: dict[str, list[str]] = defaultdict(list)
    for k in sorted(p_keys):
        b = line_base(pred[k][0])
        if b:
            by_base[b].append(k)
    pairs = []
    for k in sorted(t_keys):
        b = line_base(truth[k][0])
        if b and by_base.get(b):
            pk = by_base[b].pop(0)
            pairs.append((k, pk))
    return pairs


def score_tags(truth: dict[str, tuple[str, str]], pred: dict[str, tuple[str, str]],
               classes: list[str] | None = None, scope_by_prefix: bool = True,
               line_base_match: bool = True) -> TagScore:
    """Set match on normalized keys.

    scope_by_prefix: an extra tag whose letter prefix (HV, STR, TAHH ...) never occurs in the
    answer key is a type the key does not cover (for example hand valves when the key is the
    instrument index). Such tags are listed as out of scope and left out of precision, so
    precision measures false reads, not gaps in the answer key. They are still reported.
    """
    if classes is None:
        classes = sorted({c for _, c in truth.values()})
    key_prefixes = {tag_prefix(t) for t, _ in truth.values()}

    # Same line number, different size or spec: the tool read the drawing; the drawing and the
    # line list disagree. Count as found, list as a document discrepancy.
    line_differs: list[tuple[str, str]] = []
    if line_base_match:
        t_lines = {k for k, (_, c) in truth.items() if c == "line" and k not in pred}
        p_lines = {k for k, (_, c) in pred.items() if c == "line" and k not in truth}
        pairs = _pair_line_differs(truth, pred, t_lines, p_lines)
        if pairs:
            pred = dict(pred)
            for tk, pk in pairs:
                line_differs.append((truth[tk][0], pred[pk][0]))
                del pred[pk]
                pred[tk] = (truth[tk][0], "line")

    def in_scope(k: str) -> bool:
        return not scope_by_prefix or tag_prefix(pred[k][0]) in key_prefixes

    by_class: dict[str, ClassScore] = {}
    for cls in classes:
        t_keys = {k for k, (_, c) in truth.items() if c == cls}
        # Match on the tag itself; a tag found with the wrong class still counts as found
        # for its truth class, and the mismatch is reported separately.
        p_keys_cls = {k for k, (_, c) in pred.items() if c == cls}
        matched = t_keys & set(pred)
        extra_all = p_keys_cls - set(truth)
        extra = {k for k in extra_all if in_scope(k)}
        by_class[cls] = ClassScore(
            tag_class=cls, truth=len(t_keys), predicted=len(matched) + len(extra),
            matched=len(matched),
            missed=sorted(truth[k][0] for k in t_keys - matched),
            extra=sorted(pred[k][0] for k in extra),
            out_of_scope=sorted(pred[k][0] for k in extra_all - extra),
        )
    t_all, p_all = set(truth), set(pred)
    extra_all = p_all - t_all
    extra = {k for k in extra_all if in_scope(k)}
    overall = ClassScore(
        tag_class="all", truth=len(t_all), predicted=len(t_all & p_all) + len(extra),
        matched=len(t_all & p_all),
        missed=sorted(truth[k][0] for k in t_all - p_all),
        extra=sorted(pred[k][0] for k in extra),
        out_of_scope=sorted(pred[k][0] for k in extra_all - extra),
    )
    mismatches = sorted(
        (truth[k][0], truth[k][1], pred[k][1])
        for k in t_all & p_all if truth[k][1] != pred[k][1]
    )
    return TagScore(by_class=by_class, overall=overall, class_mismatches=mismatches,
                    line_differs=sorted(line_differs))


# ---------------------------------------------------------------- quantity scoring

@dataclass
class QtyRow:
    item_key: str
    unit: str
    truth: float
    predicted: float

    @property
    def deviation(self) -> float | None:
        """Signed fractional deviation (predicted - truth) / truth. None when truth is 0."""
        if self.truth == 0:
            return None
        return (self.predicted - self.truth) / self.truth


@dataclass
class QtyScore:
    rows: list[QtyRow]
    tolerance: float
    totals: dict[str, tuple[float, float]]  # unit -> (truth, predicted)

    def within(self) -> list[QtyRow]:
        return [r for r in self.rows if r.deviation is not None and abs(r.deviation) <= self.tolerance]

    def outside(self) -> list[QtyRow]:
        return [r for r in self.rows if r.deviation is None and r.predicted != 0
                or r.deviation is not None and abs(r.deviation) > self.tolerance]

    def under(self) -> list[QtyRow]:
        return [r for r in self.rows if r.deviation is not None and r.deviation < -self.tolerance]


def read_qty_csv(path: str | Path) -> dict[tuple[str, str], float]:
    out: dict[tuple[str, str], float] = defaultdict(float)
    with open(path, newline="", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            key = (row["item_key"].strip().upper(), row["unit"].strip().lower())
            out[key] += float(row["quantity"])
    return dict(out)


def score_quantities(truth: dict[tuple[str, str], float], pred: dict[tuple[str, str], float],
                     tolerance: float = 0.05) -> QtyScore:
    rows = [QtyRow(k[0], k[1], truth.get(k, 0.0), pred.get(k, 0.0)) for k in sorted(set(truth) | set(pred))]
    totals: dict[str, list[float]] = defaultdict(lambda: [0.0, 0.0])
    for r in rows:
        totals[r.unit][0] += r.truth
        totals[r.unit][1] += r.predicted
    return QtyScore(rows=rows, tolerance=tolerance, totals={u: (a, b) for u, (a, b) in totals.items()})


# ---------------------------------------------------------------- reports

def _pct(x: float) -> str:
    return f"{100 * x:.1f}%"


def tag_report_md(s: TagScore, title: str = "Tag extraction score", max_list: int = 50) -> str:
    lines = [f"# {title}", "",
             "| Class | In answer key | Found by tool | Correct | Precision | Recall | F1 | Outside key scope |",
             "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for c in list(s.by_class.values()) + [s.overall]:
        lines.append(f"| {c.tag_class} | {c.truth} | {c.predicted} | {c.matched} | "
                     f"{_pct(c.precision)} | {_pct(c.recall)} | {_pct(c.f1)} | {len(c.out_of_scope)} |")
    lines += ["", "Precision = share of tags found by the tool that are real. "
              "Recall = share of real tags the tool found.",
              "Outside key scope = tags of a type that never appears in the answer key (for example "
              "hand valves when the key is the instrument index). They are not counted in precision "
              "because the key cannot confirm or reject them. Add a list for that type to score them.", ""]
    if s.overall.out_of_scope:
        by_p: dict[str, int] = defaultdict(int)
        for t in s.overall.out_of_scope:
            by_p[tag_prefix(t) or "(no prefix)"] += 1
        lines += [f"## Outside key scope ({len(s.overall.out_of_scope)}), by prefix", "",
                  ", ".join(f"{p}: {n}" for p, n in sorted(by_p.items(), key=lambda x: -x[1])), ""]
    if s.line_differs:
        lines += [f"## Lines found, size or spec differs from the key ({len(s.line_differs)})", "",
                  "Counted as found: the tool read the drawing correctly, and the drawing and the "
                  "line list disagree. Review these as document discrepancies.", "",
                  "| Answer key | Drawing |", "| --- | --- |"]
        lines += [f"| {a} | {b} |" for a, b in s.line_differs[:max_list]]
        lines.append("")
    if s.miss_causes:
        lines += ["## Missed tags, by cause", "",
                  "| Class | Missed | Number not on any drawing | Number on drawing | Recall on what the drawings show |",
                  "| --- | ---: | ---: | ---: | ---: |"]
        for c in list(s.by_class.values()) + [s.overall]:
            miss = c.missed
            gone = sum(1 for t in miss if s.miss_causes.get(t) == "not_on_drawing")
            shown = c.truth - gone
            lines.append(f"| {c.tag_class} | {len(miss)} | {gone} | {len(miss) - gone} | "
                         f"{_pct(c.matched / shown) if shown else '-'} |")
        lines += ["", "Number not on any drawing: the loop or line number appears in no drawing text, so "
                  "the drawings do not show the tag (answer key or document gap, not a tool miss). "
                  "Number on drawing: the tool missed it or the drawing numbers it differently; these are "
                  "the misses to fix.", ""]
        on = sorted(t for t, v in s.miss_causes.items() if v == "on_drawing")
        if on:
            lines += [f"### Number on drawing ({len(on)})", "", ", ".join(on[:max_list])
                      + (" ..." if len(on) > max_list else ""), ""]
    if s.overall.missed:
        lines += [f"## Missed ({len(s.overall.missed)})", "", ", ".join(s.overall.missed[:max_list])
                  + (" ..." if len(s.overall.missed) > max_list else ""), ""]
    if s.overall.extra:
        lines += [f"## Extra, not in answer key ({len(s.overall.extra)})", "",
                  ", ".join(s.overall.extra[:max_list]) + (" ..." if len(s.overall.extra) > max_list else ""), ""]
    if s.class_mismatches:
        lines += [f"## Found but wrong class ({len(s.class_mismatches)})", "",
                  "| Tag | Answer key class | Tool class |", "| --- | --- | --- |"]
        lines += [f"| {t} | {a} | {b} |" for t, a, b in s.class_mismatches[:max_list]]
        lines.append("")
    return "\n".join(lines)


def qty_report_md(s: QtyScore, title: str = "Quantity score") -> str:
    lines = [f"# {title}", "", f"Tolerance: plus or minus {_pct(s.tolerance)} per item.", "",
             "| Unit | Answer key total | Tool total | Deviation |", "| --- | ---: | ---: | ---: |"]
    for unit, (t, p) in sorted(s.totals.items()):
        dev = (p - t) / t if t else 0.0
        lines.append(f"| {unit} | {t:,.2f} | {p:,.2f} | {dev:+.1%} |")
    lines += ["", f"Items within tolerance: {len(s.within())} of {len(s.rows)}.", ""]
    under = s.under()
    if under:
        lines += [f"## Under-estimated items ({len(under)}): bid risk", "",
                  "| Item | Unit | Answer key | Tool | Deviation |", "| --- | --- | ---: | ---: | ---: |"]
        lines += [f"| {r.item_key} | {r.unit} | {r.truth:,.2f} | {r.predicted:,.2f} | {r.deviation:+.1%} |" for r in under]
        lines.append("")
    over = [r for r in s.outside() if r not in under]
    if over:
        lines += [f"## Over-estimated or missing from answer key ({len(over)})", "",
                  "| Item | Unit | Answer key | Tool | Deviation |", "| --- | --- | ---: | ---: | ---: |"]
        for r in over:
            dev = f"{r.deviation:+.1%}" if r.deviation is not None else "not in key"
            lines.append(f"| {r.item_key} | {r.unit} | {r.truth:,.2f} | {r.predicted:,.2f} | {dev} |")
        lines.append("")
    return "\n".join(lines)


def write_tag_detail_csv(s: TagScore, path: str | Path) -> None:
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["tag_number", "result"])
        for t in s.overall.missed:
            cause = s.miss_causes.get(t)
            w.writerow([t, f"missed ({cause.replace('_', ' ')})" if cause else "missed"])
        for t in s.overall.extra:
            w.writerow([t, "extra"])
        for t in s.overall.out_of_scope:
            w.writerow([t, "outside key scope"])
        for t, a, b in s.class_mismatches:
            w.writerow([t, f"class {a} -> {b}"])
        for a, b in s.line_differs:
            w.writerow([a, f"size/spec differs: drawing reads {b}"])


# ---------------------------------------------------------------- quantity scoring per document

def _doc_key(name: str) -> str:
    """Drawing number of a row's document: the sheet label in brackets if present
    ("x.dxf [502-019-001]"), else the file name without extension; separators removed."""
    import re as _re
    m = _re.search(r"\[([^\]]+)\]\s*$", name)
    base = m.group(1) if m else _re.sub(r"\.(dxf|pdf|dwg|json)$", "", name.strip(), flags=_re.I)
    return _re.sub(r"[^A-Z0-9]", "", base.upper())


def read_qty_by_document(path: str | Path) -> dict[str, dict[tuple[str, str], float]]:
    """CSV with document, item_key, quantity and optional unit (default nos)."""
    out: dict[str, dict[tuple[str, str], float]] = defaultdict(lambda: defaultdict(float))
    with open(path, newline="", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            unit = (row.get("unit") or "nos").strip().lower()
            out[row["document"].strip()][(row["item_key"].strip().upper(), unit)] += float(row["quantity"] or 0)
    return out


@dataclass
class DocQtyScore:
    score: QtyScore                                  # items summed over the scored documents
    per_doc: list[tuple[str, float, float]]          # document, key total, tool total (scored)
    not_populated: list[tuple[str, float]]           # key document with zero quantity: tool total
    not_in_key: list[tuple[str, float]]              # tool document with no key column: tool total
    key_without_tool: list[tuple[str, float]]        # key document the tool has no rows for


def score_quantities_by_document(truth_docs, pred_docs, tolerance: float = 0.05) -> DocQtyScore:
    """Compare document by document. Key documents whose quantities are all zero are treated as
    not populated (a working take-off often leaves sheets blank): they are listed with the tool's
    count, not scored. The key itself is never changed."""
    tkeys = {_doc_key(d): d for d in truth_docs}
    match: dict[str, str] = {}                       # pred doc -> truth doc
    for pd in pred_docs:
        k = _doc_key(pd)
        hit = tkeys.get(k) or next((tkeys[t] for t in tkeys if t and (k.endswith(t) or t.endswith(k))), None)
        if hit:
            match[pd] = hit
    tool_by_truth: dict[str, dict] = defaultdict(lambda: defaultdict(float))
    not_in_key = []
    for pd, items in pred_docs.items():
        if pd in match:
            for k, n in items.items():
                tool_by_truth[match[pd]][k] += n
        else:
            not_in_key.append((pd, sum(items.values())))
    truth_sum, pred_sum = defaultdict(float), defaultdict(float)
    per_doc, not_pop, key_only = [], [], []
    for td, items in truth_docs.items():
        tt = sum(items.values())
        tool = tool_by_truth.get(td, {})
        pt = sum(tool.values())
        if tt == 0:
            not_pop.append((td, pt))
            continue
        if not tool:
            key_only.append((td, tt))
        per_doc.append((td, tt, pt))
        for k, n in items.items():
            truth_sum[k] += n
        for k, n in tool.items():
            pred_sum[k] += n
    return DocQtyScore(score_quantities(dict(truth_sum), dict(pred_sum), tolerance), per_doc,
                       sorted(not_pop), sorted(not_in_key), sorted(key_only))


def doc_qty_report_md(s: DocQtyScore, title: str = "Quantity score by document", worst: int = 15) -> str:
    L = [qty_report_md(s.score, title), "",
         f"Scored documents: {len(s.per_doc)}. Key documents with no quantities (not populated, not "
         f"scored): {len(s.not_populated)}, where the tool counts "
         f"{sum(n for _, n in s.not_populated):,.0f}. Tool documents with no key column: {len(s.not_in_key)}.", ""]
    if s.per_doc:
        rows = sorted(s.per_doc, key=lambda r: -abs(r[2] - r[1]))[:worst]
        L += [f"## Largest differences by document (top {len(rows)})", "",
              "| Document | Answer key | Tool | Difference |", "| --- | ---: | ---: | ---: |"]
        L += [f"| {d} | {t:,.0f} | {p:,.0f} | {p - t:+,.0f} |" for d, t, p in rows]
        within = sum(1 for _, t, p in s.per_doc if t and abs(p - t) / t <= s.score.tolerance)
        L += ["", f"Documents within tolerance on total count: {within} of {len(s.per_doc)}.", ""]
    if s.not_populated:
        L += ["## Not populated in the key (not scored)", "", "| Document | Tool count |", "| --- | ---: |"]
        L += [f"| {d} | {n:,.0f} |" for d, n in s.not_populated] + [""]
    if s.key_without_tool:
        L += ["## Key documents the tool has no rows for", "", "| Document | Answer key |", "| --- | ---: |"]
        L += [f"| {d} | {n:,.0f} |" for d, n in s.key_without_tool] + [""]
    if s.not_in_key:
        L += ["## Tool documents not in the key", "", "| Document | Tool count |", "| --- | ---: |"]
        L += [f"| {d} | {n:,.0f} |" for d, n in s.not_in_key] + [""]
    return "\n".join(L)
