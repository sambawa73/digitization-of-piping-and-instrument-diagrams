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


def _symbols(results: list[ExtractionResult]) -> Counter:
    return Counter(s[0] for r in results for s in r.symbols)


def diff_md(old: list[ExtractionResult], new: list[ExtractionResult], prefixes: list[str] | None = None) -> str:
    from .score import tag_prefix
    a, b = _tags(old), _tags(new)
    keep = (lambda t: tag_prefix(t) in {p.upper() for p in prefixes}) if prefixes else (lambda t: True)
    removed = sorted(a[k] for k in a.keys() - b.keys() if keep(a[k][0]))
    added = sorted(b[k] for k in b.keys() - a.keys() if keep(b[k][0]))
    L = ["# Changes between issues", "",
         f"Old: {', '.join(r.document for r in old)}; new: {', '.join(r.document for r in new)}.", "",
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
