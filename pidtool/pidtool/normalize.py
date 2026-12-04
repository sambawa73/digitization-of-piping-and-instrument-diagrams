"""Recognize and normalize tag numbers and line numbers from raw drawing text."""

from __future__ import annotations

import re
from dataclasses import dataclass

from .conventions import Conventions, clean_text
from .model import TagClass


@dataclass
class Parsed:
    tag_number: str
    tag_class: TagClass
    attributes: dict[str, str]


class TagParser:
    def __init__(self, conventions: Conventions | None = None):
        self.c = conventions or Conventions()
        self._instr = self.c.instrument_pattern()
        self._equip = self.c.equipment_pattern()
        self._line = self.c.line_pattern()
        self._equip_prefixes = set(self.c.equipment_prefixes)
        self._exclude = [re.compile(r) for r in self.c.exclude_regexes]

    def parse(self, raw: str) -> Parsed | None:
        """Return the normalized tag if raw text is a tag or line number, else None."""
        text = clean_text(raw)
        if not text or any(p.match(text) for p in self._exclude):
            return None

        m = self._line.match(text.replace(" ", ""))
        if m:
            size = m["size"].replace("IN", '"')
            number = f'{size}-{m["service"]}-{m["number"]}-{m["spec"]}{m["insulation"] or ""}'
            return Parsed(number, TagClass.LINE, {
                "size": size, "service": m["service"], "line_no": m["number"],
                "spec": m["spec"], "insulation": (m["insulation"] or "").lstrip("-"),
            })

        compact = text.replace(" ", "-")

        # Equipment before instrument: "P-101A" would otherwise fail the instrument rule anyway,
        # but "TK-101" fits both patterns; equipment prefixes are an explicit project list.
        m = self._equip.match(compact)
        if m and m["prefix"] in self._equip_prefixes:
            number = f'{m["area"]}{m["prefix"]}-{m["num"]}'
            return Parsed(number, TagClass.EQUIPMENT, {"prefix": m["prefix"]})

        m = self._instr.match(compact)
        if m:
            func = m["func"]
            number = f'{m["area"]}{func}-{m["loop"]}'
            is_valve = func in self.c.manual_valve_prefixes or any(
                func.endswith(s) for s in self.c.valve_function_suffixes
            )
            cls = TagClass.VALVE if is_valve else TagClass.INSTRUMENT
            return Parsed(number, cls, {"function": func, "loop": m["loop"]})

        return None


def normalize_key(tag_number: str) -> str:
    """Comparison key: ignore separators and spacing so 'FT 1001' == 'FT-1001' == 'FT1001'."""
    t = clean_text(tag_number)
    return "".join(ch for ch in t if ch.isalnum() or ch in '"/.')
