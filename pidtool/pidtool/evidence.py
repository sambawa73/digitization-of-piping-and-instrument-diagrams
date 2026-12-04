"""Self-check of extracted tags against the drawing itself, where no answer key exists.

A tag that has a drawn symbol beside it (valve, instrument bubble, equipment outline block) is
supported by the drawing. A tag with no symbol nearby is a note, a cross-reference or a misread.
The report gives, per tag prefix, how many tags are supported and by which symbols, so a type
the answer key does not cover (for example hand valves) still gets an accuracy signal.

Limit: evidence is "a symbol is near", not "the right symbol is near". The symbol names per
prefix are listed so a wrong pairing (an HV tag next to a pipe support block) is visible.
"""

from __future__ import annotations

import csv
from collections import Counter, defaultdict
from pathlib import Path

from .model import ExtractionResult
from .score import tag_prefix


def evidence_rows(results: list[ExtractionResult]) -> list[dict]:
    rows = []
    for res in results:
        for t in res.tags:
            if "symbol" not in t.attributes:
                continue
            rows.append({"document": res.document, "tag": t.tag_number, "class": t.tag_class.value,
                         "prefix": tag_prefix(t.tag_number), "symbol": t.attributes.get("symbol", ""),
                         "symbol_dist": t.attributes.get("symbol_dist", "")})
    return rows


def evidence_report_md(rows: list[dict], prefixes: list[str] | None = None, top: int = 3) -> str:
    by_p: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        by_p[r["prefix"]].append(r)
    keys = prefixes or sorted(by_p, key=lambda p: -len(by_p[p]))
    L = ["# Symbol evidence for extracted tags", "",
         "| Prefix | Tags | With a symbol nearby | Share | Most common symbols |",
         "| --- | ---: | ---: | ---: | --- |"]
    for p in keys:
        rs = by_p.get(p, [])
        if not rs:
            continue
        hit = [r for r in rs if r["symbol"]]
        common = Counter(r["symbol"] for r in hit).most_common(top)
        L.append(f"| {p} | {len(rs)} | {len(hit)} | {len(hit) / len(rs):.1%} | "
                 + ", ".join(f"{n} ({c})" for n, c in common) + " |")
    L += ["", "A tag with a symbol nearby is supported by the drawing; one without is a note, a "
          "cross-reference or a misread. Check that the symbols listed match the tag type.", ""]
    return "\n".join(L)


def write_evidence_csv(rows: list[dict], path: str | Path) -> None:
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["document", "tag", "class", "prefix", "symbol", "symbol_dist"])
        w.writeheader()
        w.writerows(rows)
