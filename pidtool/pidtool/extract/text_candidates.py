"""Build tag candidates from positioned words, independent of file format.

Drawings rarely print a tag as one clean string:
  * Instrument bubbles stack the function letters above the loop number ("FT" over "1001").
  * Line numbers and equipment tags are sometimes split into words by the CAD font or PDF writer.
This module joins nearby words into candidates and keeps those the TagParser accepts.

Coordinates are y-down (PDF convention). DXF callers flip y before calling.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from ..model import SourceRef, Tag
from ..normalize import TagParser, normalize_key

_LETTERS = re.compile(r"^[A-Z]{1,5}$")
_LOOP = re.compile(r"^\d{1,3}-?\d{2,6}[A-Z]?$|^\d{3,6}[A-Z]?$")
_SUFFIX = re.compile(r"^\d{1,3}[A-Z]?$|^[A-Z]$|^\d{1,3}(?:/\d{1,3})+$")
_SHARED_SUFFIX = re.compile(r"^(?P<base>.*?[-\s])(?P<first>\d{1,3})(?P<rest>(?:/\d{1,3})+)$")


def expand_shared_suffix(text: str) -> list[str]:
    """One bubble or label shared by several tags: HZS-81100-01/02 -> HZS-81100-01, HZS-81100-02.
    Only a trailing number group separated by '/' is expanded; anything else is returned as is."""
    m = _SHARED_SUFFIX.match(text)
    if not m:
        return [text]
    parts = [m.group("first")] + m.group("rest").strip("/").split("/")
    width = len(m.group("first"))
    return [m.group("base") + p.zfill(width) for p in parts]


@dataclass
class Word:
    text: str
    x0: float
    top: float
    x1: float
    bottom: float

    @property
    def cx(self) -> float:
        return (self.x0 + self.x1) / 2

    @property
    def h(self) -> float:
        return max(self.bottom - self.top, 1e-6)


def _bbox(ws: list[Word]) -> tuple[float, float, float, float]:
    return (min(w.x0 for w in ws), min(w.top for w in ws), max(w.x1 for w in ws), max(w.bottom for w in ws))


def _below(a: Word, pool: list[Word], tol: float = 1.0) -> Word | None:
    """The word in `pool` directly under `a`, centred on it, nearest first. `tol` widens the
    gap and centring limits (OCR boxes hug the glyphs, so bubble rows look further apart)."""
    best, best_gap = None, None
    for b in pool:
        if b is a:
            continue
        gap = b.top - a.bottom
        if gap < -0.3 * a.h or gap > 1.2 * tol * max(a.h, b.h):
            continue
        if abs(a.cx - b.cx) > 0.6 * tol * max(a.x1 - a.x0, b.x1 - b.x0, a.h):
            continue
        if best is None or gap < best_gap:
            best, best_gap = b, gap
    return best


def _stacked(words: list[Word], tol: float = 1.0) -> list[tuple[str, list[Word], float]]:
    """Instrument bubble text: function letters above a loop number, optionally with a
    third row (suffix or sequence, e.g. PT / 30001 / 04). The three-row reading is offered
    first; if the project rules reject it, the two-row reading is still tried."""
    letters = [w for w in words if _LETTERS.match(w.text)]
    loops = [w for w in words if _LOOP.match(w.text)]
    suffixes = [w for w in words if _SUFFIX.match(w.text)]
    out = []
    for a in letters:
        b = _below(a, loops, tol)
        if b is None:
            continue
        c = _below(b, suffixes, tol)
        if c is not None:
            out.append((f"{a.text}-{b.text}-{c.text}", [a, b, c], 0.95))
        out.append((f"{a.text}-{b.text}", [a, b], 0.9))
    return out


def _stacked_pairs(words: list[Word]) -> list[tuple[str, list[Word]]]:
    """Two-row bubbles only (kept for callers and tests)."""
    return [(t, ws) for t, ws, conf in _stacked(words) if len(ws) == 2]


def _horizontal_runs(words: list[Word], max_words: int = 4) -> list[tuple[str, list[Word]]]:
    """Adjacent words on one baseline, joined with '-' and with ''."""
    rows = sorted(words, key=lambda w: (round(w.top / max(w.h, 1e-6)), w.x0))
    out = []
    for i, w in enumerate(rows):
        run = [w]
        for nxt in rows[i + 1:]:
            last = run[-1]
            same_line = abs(nxt.top - last.top) < 0.4 * last.h and abs(nxt.bottom - last.bottom) < 0.4 * last.h
            gap = nxt.x0 - last.x1
            if not same_line or gap < -0.2 * last.h or gap > 1.0 * last.h:
                continue
            run.append(nxt)
            if len(run) >= 2:
                texts = [r.text for r in run]
                out.append(("-".join(texts), list(run)))
                out.append(("".join(texts), list(run)))
            if len(run) >= max_words:
                break
    return out


def tags_from_words(words: list[Word], parser: TagParser, document: str, sheet: int,
                    method: str, stack_tol: float = 1.0) -> list[Tag]:
    """Return one Tag per distinct tag found on the sheet (first occurrence kept, count recorded).
    stack_tol > 1 widens the bubble-row joining limits (used for OCR words)."""
    words = [w for w in words if w.text.strip()]
    candidates: list[tuple[str, list[Word], float]] = [(w.text, [w], 1.0) for w in words]
    candidates += _stacked(words, stack_tol)
    candidates += [(t, ws, 0.8) for t, ws in _horizontal_runs(words)]

    found: dict[str, Tag] = {}
    used_words: set[int] = set()
    # Prefer single words, then bubbles, then joined runs; a word used by a stronger candidate
    # is not reused by a weaker one, which stops fragments being reported as extra tags.
    for text, ws, conf in sorted(candidates, key=lambda c: -c[2]):
        ids = {id(w) for w in ws}
        if conf < 1.0 and ids & used_words:
            continue
        variants = expand_shared_suffix(text)
        parsed_all = [parser.parse(v) for v in variants]
        if not all(parsed_all):
            if len(variants) > 1:
                continue
            parsed_all = []
        if not parsed_all:
            continue
        used_words |= ids
        for parsed in parsed_all:
            key = normalize_key(parsed.tag_number)
            if key in found:
                found[key].attributes["occurrences"] = str(int(found[key].attributes.get("occurrences", "1")) + 1)
                continue
            attrs = {**parsed.attributes, "occurrences": "1"}
            if len(parsed_all) > 1:
                attrs["shared_label"] = text
            found[key] = Tag(
                tag_number=parsed.tag_number, tag_class=parsed.tag_class, raw_text=text,
                attributes=attrs,
                source=SourceRef(document=document, sheet=sheet, bbox=_bbox(ws), method=method),
                confidence=conf,
            )
    return list(found.values())
