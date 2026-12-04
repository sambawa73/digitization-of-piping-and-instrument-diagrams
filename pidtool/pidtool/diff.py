"""Compare two issues of the same drawings: tags added and removed, symbol counts changed.

Estimating meets this every bid (tender issue against a later issue, or a take-off made from an
older issue than it says). On the first project it showed a take-off counted from issue 1 while
the drawings were at issue 2.
"""

from __future__ import annotations

from collections import Counter

from .model import ExtractionResult
from .normalize import normalize_key


def _tags(results: list[ExtractionResult]) -> dict[str, tuple[str, str]]:
    out = {}
    for r in results:
        for t in r.tags:
            out.setdefault(normalize_key(t.tag_number), (t.tag_number, t.tag_class.value))
    return out


def _names(results: list[ExtractionResult]) -> str:
    out = []
    for r in results:
        if r.sheets:
            out.append(f"{r.document} [{', '.join(s.get('label') or str(s['index']) for s in r.sheets)}]")
        else:
            out.append(r.document)
    return ", ".join(out)


def _by_sheet(results: list[ExtractionResult]) -> dict[str, set[str]]:
    """Tag keys per drawing number (sheet label; file name when the file is not split)."""
    from .score import _doc_key
    out: dict[str, set[str]] = {}
    for r in results:
        labels = {s["index"]: s.get("label") or "" for s in r.sheets}
        for t in r.tags:
            sh = t.source.sheet if t.source else 1
            lab = labels.get(sh) or r.document
            out.setdefault(_doc_key(f"[{lab}]") if labels.get(sh) else _doc_key(lab), set()).add(normalize_key(t.tag_number))
    return out


def sheet_changes_md(old: list[ExtractionResult], new: list[ExtractionResult]) -> str:
    """Per drawing number: tags removed and added. Shows which sheets changed between issues."""
    a, b = _by_sheet(old), _by_sheet(new)
    rows = []
    for k in sorted(set(a) | set(b)):
        x, y = a.get(k, set()), b.get(k, set())
        rows.append((k, len(x - y), len(y - x), len(x & y), "old only" if not y else "new only" if not x else ""))
    changed = [r for r in rows if r[1] or r[2]]
    L = ["## Changes by drawing number", "",
         f"Drawing numbers {len(rows)}, changed {len(changed)}.", "",
         "| Drawing | Removed | Added | Unchanged | Note |", "| --- | ---: | ---: | ---: | --- |"]
    L += [f"| {k} | {r} | {ad} | {u} | {n} |" for k, r, ad, u, n in sorted(changed, key=lambda r: -(r[1] + r[2]))]
    return "\n".join(L) + "\n"


def _symbols(results: list[ExtractionResult]) -> Counter:
    return Counter(s[0] for r in results for s in r.symbols)


def diff_md(old: list[ExtractionResult], new: list[ExtractionResult], prefixes: list[str] | None = None) -> str:
    from .score import tag_prefix
    a, b = _tags(old), _tags(new)
    keep = (lambda t: tag_prefix(t) in {p.upper() for p in prefixes}) if prefixes else (lambda t: True)
    removed = sorted(a[k] for k in a.keys() - b.keys() if keep(a[k][0]))
    added = sorted(b[k] for k in b.keys() - a.keys() if keep(b[k][0]))
    L = ["# Changes between issues", "",
         f"Old: {_names(old)}; new: {_names(new)}.", "",
         f"Tags removed {len(removed)}, added {len(added)}, in both {len(a.keys() & b.keys())}.", ""]
    by_cls = Counter(c for _, c in removed), Counter(c for _, c in added)
    if removed or added:
        L += ["| Class | Removed | Added |", "| --- | ---: | ---: |"]
        L += [f"| {c} | {by_cls[0][c]} | {by_cls[1][c]} |" for c in sorted(set(by_cls[0]) | set(by_cls[1]))] + [""]
    if removed:
        L += ["## Removed", "", ", ".join(t for t, _ in removed), ""]
    if added:
        L += ["## Added", "", ", ".join(t for t, _ in added), ""]
    sa, sb = _symbols(old), _symbols(new)
    ch = sorted((n, sa[n], sb[n]) for n in set(sa) | set(sb) if sa[n] != sb[n])
    if ch:
        L += ["## Symbol counts changed", "", "| Block | Old | New | Change |", "| --- | ---: | ---: | ---: |"]
        L += [f"| {n} | {x} | {y} | {y - x:+d} |" for n, x, y in sorted(ch, key=lambda r: -abs(r[2] - r[1]))] + [""]
    return "\n".join(L)
