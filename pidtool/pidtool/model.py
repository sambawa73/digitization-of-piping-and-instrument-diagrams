"""Tag-based data model.

Every extracted item is a Tag (equipment, instrument, valve, line) that points back to the
document, sheet and location it came from. Field names follow CFIHOS concepts (tag number,
tag class, document reference) so the same records can later feed a client digital handover.

Verification status is explicit: nothing extracted by software is "verified" until an
engineer approves it.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from enum import Enum
from pathlib import Path


class TagClass(str, Enum):
    INSTRUMENT = "instrument"
    EQUIPMENT = "equipment"
    VALVE = "valve"
    LINE = "line"
    SYMBOL = "symbol"        # graphical symbol not yet classified (e.g. DXF block)
    UNKNOWN = "unknown"


class Verification(str, Enum):
    EXTRACTED = "extracted"          # produced by software, not reviewed
    VERIFIED = "verified"            # approved by an engineer
    REJECTED = "rejected"            # reviewed and found wrong


@dataclass
class SourceRef:
    document: str                    # file name or document number
    sheet: int                       # 1-based page / layout index
    bbox: tuple[float, float, float, float] | None = None  # x0, y0, x1, y1 in sheet units
    method: str = ""                 # e.g. "pdf-text", "dxf-insert", "dxf-text"


@dataclass
class Tag:
    tag_number: str                  # normalized, e.g. "FT-1001"
    tag_class: TagClass
    raw_text: str = ""               # text as found on the drawing
    attributes: dict[str, str] = field(default_factory=dict)  # e.g. size, spec, function letters
    source: SourceRef | None = None
    confidence: float = 1.0
    verification: Verification = Verification.EXTRACTED


@dataclass
class SheetIntegrity:
    document: str
    sheet: int
    status: str                      # see integrity.Status
    reasons: list[str] = field(default_factory=list)
    metrics: dict[str, float] = field(default_factory=dict)


@dataclass
class ExtractionResult:
    document: str
    tags: list[Tag] = field(default_factory=list)
    integrity: list[SheetIntegrity] = field(default_factory=list)
    symbol_counts: dict[str, int] = field(default_factory=dict)  # block/symbol name -> count
    texts: list[str] = field(default_factory=list)  # every distinct text string read (for miss diagnosis)
    words: list[list] = field(default_factory=list)  # [text, x0, top, height] per word, y-down (miss diagnosis)
    symbols: list[list] = field(default_factory=list)  # [block name, x, y] per drawn symbol, y-down
    text_height: float = 0.0                           # median text height, drawing units
    # drawing sheets found in one file (DXF model spaces often hold several side by side):
    # {index, label, method, bbox [x0, top, x1, bottom], n_words, n_symbols, title_texts}.
    # When present, words carry the sheet index as a 5th element and symbols as a 4th; 0 = outside.
    sheets: list[dict] = field(default_factory=list)

    def to_json(self) -> str:
        return json.dumps(asdict(self), indent=2, default=_enum_value)

    def save(self, path: str | Path) -> None:
        Path(path).write_text(self.to_json(), encoding="utf-8")

    @classmethod
    def load(cls, path: str | Path) -> "ExtractionResult":
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        tags = []
        for t in data.get("tags", []):
            src = t.get("source")
            tags.append(Tag(
                tag_number=t["tag_number"],
                tag_class=TagClass(t["tag_class"]),
                raw_text=t.get("raw_text", ""),
                attributes=t.get("attributes", {}),
                source=SourceRef(**{**src, "bbox": tuple(src["bbox"]) if src.get("bbox") else None}) if src else None,
                confidence=t.get("confidence", 1.0),
                verification=Verification(t.get("verification", "extracted")),
            ))
        integ = [SheetIntegrity(**s) for s in data.get("integrity", [])]
        return cls(document=data["document"], tags=tags, integrity=integ,
                   symbol_counts=data.get("symbol_counts", {}), texts=data.get("texts", []),
                   words=data.get("words", []), symbols=data.get("symbols", []),
                   text_height=data.get("text_height", 0.0), sheets=data.get("sheets", []))


def _enum_value(o):
    if isinstance(o, Enum):
        return o.value
    raise TypeError(f"not serializable: {type(o)}")
