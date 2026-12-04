"""Tagging conventions: how tag numbers and line numbers are written on a project.

Every client and project numbers tags differently, so the rules are data, not code. A project
can override any field (for example from a JSON file next to the drawings). The defaults follow
ISA-5.1 style instrument tags and common EPC line-number layouts.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

# Unicode look-alikes seen in PDF text and CAD fonts.
_DASHES = "‐‑‒–—―−­"
_INCH_MARKS = "″“”ʺˮ"


_ACAD_SPECIAL = {"C": "\u00d8", "D": "\u00b0", "P": "\u00b1"}


def strip_acad_codes(s: str) -> str:
    """Remove AutoCAD TEXT control codes: %%U / %%O / %%K (underline, overline, strike
    toggles) are dropped, %%C %%D %%P become the diameter, degree and plus-minus signs,
    %%nnn becomes the character with that code, and %%% becomes %."""
    s = re.sub(r"%%(\d{3})", lambda m: chr(int(m.group(1))), s)
    s = re.sub(r"%%[UuOoKk]", "", s)
    s = re.sub(r"%%([CcDdPp])", lambda m: _ACAD_SPECIAL[m.group(1).upper()], s)
    return s.replace("%%%", "%")


def clean_text(s: str) -> str:
    """Strip CAD control codes, uppercase, unify dash and inch-mark characters, collapse
    whitespace."""
    s = strip_acad_codes(s)
    for ch in _DASHES:
        s = s.replace(ch, "-")
    for ch in _INCH_MARKS:
        s = s.replace(ch, '"')
    s = s.replace("''", '"')
    return re.sub(r"\s+", " ", s.strip().upper())


@dataclass
class Conventions:
    # Equipment prefixes (letters before the number). Order does not matter.
    equipment_prefixes: list[str] = field(default_factory=lambda: [
        "TK", "T", "P", "E", "V", "C", "K", "PK", "M", "H", "F", "D", "R", "X", "AG", "SK",
    ])
    # Instrument function letters ending in these are classed as valves (control, on/off,
    # shutdown, relief). Everything else matching the instrument pattern is an instrument.
    valve_function_suffixes: list[str] = field(default_factory=lambda: ["V", "CV", "SV"])
    # Hand valve tag prefixes when the project tags manual valves.
    manual_valve_prefixes: list[str] = field(default_factory=lambda: ["HV", "MV", "BV", "GV", "CHV"])
    # Optional area/unit prefix before the tag, e.g. "10-FT-1001".
    area_prefix_regex: str = r"(?:\d{1,3}-)?"
    loop_number_regex: str = r"\d{3,6}[A-Z]?"
    equipment_number_regex: str = r"\d{2,5}[A-Z]?(?:/[A-Z])?"
    # Line number: size - service - number - spec [- insulation]
    line_size_regex: str = r'(?:\d+(?:\.\d+)?(?:-\d/\d)?"|\d+(?:\.\d+)?IN|DN\d{2,4}|\d+(?:\.\d+)?(?:-\d/\d)?(?=-))'
    line_service_regex: str = r"[A-Z]{1,4}"
    line_number_regex: str = r"\d{3,6}"
    line_spec_regex: str = r"[A-Z0-9]{2,8}"
    line_insulation_regex: str = r"(?:-[A-Z]{1,3})?"
    # Text that looks like a tag but is not one: drawing and document numbers in title blocks
    # and notes. Matched against cleaned text before tag parsing.
    exclude_regexes: list[str] = field(default_factory=lambda: [
        r"^\d{2,5}-(?:PID|PFD|DWG|ISO|GA|PP|PLT|SLD|LAY|DS|SPC)-\d+",
        r"^(?:DWG|DRG|DOC|REV|SHT|SHEET)\b",
    ])

    @classmethod
    def load(cls, path: str | Path | None) -> "Conventions":
        if path is None:
            return cls()
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls(**data)

    # ---- compiled patterns -------------------------------------------------------------
    def instrument_pattern(self) -> re.Pattern:
        # ISA-5.1: 2 to 5 function letters, then loop number. Separator optional on drawings.
        return re.compile(
            rf"^(?P<area>{self.area_prefix_regex})(?P<func>[A-Z]{{2,5}})[- ]?(?P<loop>{self.loop_number_regex})$"
        )

    def equipment_pattern(self) -> re.Pattern:
        prefixes = "|".join(sorted(map(re.escape, self.equipment_prefixes), key=len, reverse=True))
        return re.compile(
            rf"^(?P<area>{self.area_prefix_regex})(?P<prefix>{prefixes})[- ]?(?P<num>{self.equipment_number_regex})$"
        )

    def line_pattern(self) -> re.Pattern:
        return re.compile(
            rf"^(?P<size>{self.line_size_regex})-(?P<service>{self.line_service_regex})-"
            rf"(?P<number>{self.line_number_regex})-(?P<spec>{self.line_spec_regex})"
            rf"(?P<insulation>{self.line_insulation_regex})$"
        )
