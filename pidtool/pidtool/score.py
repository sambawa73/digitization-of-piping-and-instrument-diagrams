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


def load_predicted_many(paths: list[str | Path]) -> tuple[dict[str, tuple[str, str]], list[str]]:
    """Tags from several extraction files (JSON or CSV), plus every text string the JSON
    files recorded, for diagnosing misses."""
    tags: dict[str, tuple[str, str]] = {}
    texts: set[str] = set()
    for path in paths:
        p = Path(path)
        if p.suffix.lower() == ".json":
            res = ExtractionResult.load(p)
            for k, v in tags_from_result(res).items():
                tags.setdefault(k, v)
            texts.update(res.texts)
        else:
            for k, v in read_tag_csv(p).items():
                tags.setdefault(k, v)
    return tags, sorted(texts)


def _digits(s: str) -> str:
    return "".join(re.findall(r"\d+", s))


def core_digits(tag: str, tag_class: str) -> str:
    """Loop or line number digits that must appear somewhere on the drawing if the tag is drawn:
    PT-300-09-08 -> 30009 (suffix dropped, it is often a separate bubble row);
    L-940-08-4"-A3A -> 94008; TK-100-05 -> 100."""
    if tag_class == "line":
        b = line_base(tag)
        return _digits(b) if b else _digits(tag)
    groups = re.findall(r"\d+", tag)
    return "".join(groups[:-1]) if len(groups) >= 2 else "".join(groups)


def classify_misses(s: "TagScore", truth: dict[str, tuple[str, str]], texts: list[str]) -> None:
    """For each missed tag, record whether its loop or line number appears anywhere in the
    drawing text. not_on_drawing = the drawings do not show it (an answer key or document
    gap, not a tool miss); on_drawing = the number is there, so the tool failed to assemble
    the tag, or the drawing numbers it differently. Needs extraction JSON (texts)."""
    if not texts:
        return
    digit_texts = [_digits(t) for t in texts]
    digit_texts = [d for d in digit_texts if d]
    cls_of = {v[0]: v[1] for v in truth.values()}
    for tag in s.overall.missed:
        core = core_digits(tag, cls_of.get(tag, ""))
        if not core:
            continue
        s.miss_causes[tag] = "on_drawing" if any(core in d for d in digit_texts) else "not_on_drawing"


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
