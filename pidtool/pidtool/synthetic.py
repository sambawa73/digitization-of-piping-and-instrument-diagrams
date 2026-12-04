"""Synthetic P&ID-style test sheets with a known answer key.

Purpose: exercise the pipeline end to end before real Chemie-Tech drawings are available.
Sheets include the hard cases seen on real drawings: instrument bubbles (letters over loop
number), vertical line numbers, equipment tags, valve tags, title-block and note text that
must NOT be picked up, plus degraded variants (raster scan, fragmented geometry).

These sheets prove the plumbing works. They do not prove accuracy on real drawings.
"""

from __future__ import annotations

import csv
import io
import random
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class SheetSpec:
    equipment: list[str] = field(default_factory=list)
    instruments: list[str] = field(default_factory=list)  # "FT-1001"
    valves: list[str] = field(default_factory=list)       # "XV-1001"
    lines: list[str] = field(default_factory=list)        # '6"-P-1001-A1A'

    def answer_rows(self) -> list[tuple[str, str]]:
        return ([(t, "equipment") for t in self.equipment] + [(t, "instrument") for t in self.instruments]
                + [(t, "valve") for t in self.valves] + [(t, "line") for t in self.lines])


def make_spec(seed: int = 1, n_equipment: int = 6, n_instruments: int = 18, n_valves: int = 8,
              n_lines: int = 12, area: int = 1) -> SheetSpec:
    rnd = random.Random(seed)
    eq_prefixes = ["TK", "P", "E", "V", "PK"]
    instr_funcs = ["FT", "PT", "TT", "LT", "LI", "PI", "TI", "FI", "LSHH", "LSLL", "PSH", "TE", "FIC", "LIC"]
    valve_funcs = ["XV", "FV", "LV", "PV", "PSV", "SDV"]
    services = ["P", "FO", "GO", "CW", "N", "VR", "D"]
    sizes = ['2"', '3"', '4"', '6"', '8"', '10"', '12"']
    specs = ["A1A", "B1A", "A3B", "CS1", "D2A"]
    spec = SheetSpec()
    used: set[str] = set()

    def uniq(make):
        while True:
            t = make()
            if t not in used:
                used.add(t)
                return t

    for _ in range(n_equipment):
        spec.equipment.append(uniq(lambda: f"{rnd.choice(eq_prefixes)}-{area}{rnd.randint(0, 99):02d}{rnd.choice(['', 'A', 'B'])}"))
    for _ in range(n_instruments):
        spec.instruments.append(uniq(lambda: f"{rnd.choice(instr_funcs)}-{area}{rnd.randint(0, 999):03d}"))
    for _ in range(n_valves):
        spec.valves.append(uniq(lambda: f"{rnd.choice(valve_funcs)}-{area}{rnd.randint(0, 999):03d}"))
    for _ in range(n_lines):
        spec.lines.append(uniq(lambda: f"{rnd.choice(sizes)}-{rnd.choice(services)}-{area}{rnd.randint(0, 999):03d}-{rnd.choice(specs)}"))
    return spec


def write_answer_key(spec: SheetSpec, path: str | Path) -> None:
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["tag_number", "tag_class"])
        w.writerows(spec.answer_rows())


# ------------------------------------------------------------------------- PDF

def write_pdf(spec: SheetSpec, path: str | Path, seed: int = 1, fragment: bool = False) -> None:
    """A3 landscape vector sheet. fragment=True explodes every line into 0.5 pt pieces."""
    from reportlab.lib.pagesizes import A3, landscape
    from reportlab.pdfgen import canvas

    rnd = random.Random(seed)
    W, H = landscape(A3)
    c = canvas.Canvas(str(path), pagesize=(W, H))

    def line(x0, y0, x1, y1):
        if not fragment:
            c.line(x0, y0, x1, y1)
            return
        n = max(int(((x1 - x0) ** 2 + (y1 - y0) ** 2) ** 0.5 / 0.5), 1)
        for k in range(n):
            a, b = k / n, (k + 1) / n
            c.line(x0 + (x1 - x0) * a, y0 + (y1 - y0) * a, x0 + (x1 - x0) * b, y0 + (y1 - y0) * b)

    # Border and title block with text that must not be read as tags.
    c.setLineWidth(1.2)
    line(20, 20, W - 20, 20); line(W - 20, 20, W - 20, H - 20)
    line(W - 20, H - 20, 20, H - 20); line(20, H - 20, 20, 20)
    c.setFont("Helvetica", 7)
    tb_x = W - 300
    for k, txt in enumerate(["CHEMIE-TECH DCC", "DWG NO. 100-PID-001", "REV 2", "SCALE NTS",
                             "PROJECT 2026-STORAGE TERMINAL", "SHEET 1 OF 1"]):
        c.drawString(tb_x, 30 + 12 * k, txt)
    for k, txt in enumerate(["NOTES:", "1. ALL DIMENSIONS IN MM UNLESS NOTED.", "2. SEE DWG 100-PID-002 FOR TANK DETAILS.",
                             "3. HOLD 4 PENDING VENDOR DATA."]):
        c.drawString(30, 100 - 11 * k, txt)

    # Equipment: rectangles with tag below.
    c.setFont("Helvetica-Bold", 9)
    for k, tag in enumerate(spec.equipment):
        x, y = 70 + k * 170, H - 200
        c.rect(x, y, 90, 110)
        c.drawCentredString(x + 45, y - 14, tag)

    # Lines: horizontal runs with the line number above; every third one vertical.
    c.setFont("Helvetica", 7)
    c.setLineWidth(0.8)
    for k, ln in enumerate(spec.lines):
        if k % 3 == 2:
            x = 80 + (k // 3) * 140
            y0, y1 = 140, H - 240
            line(x, y0, x, y1)
            c.saveState(); c.translate(x - 4, (y0 + y1) / 2); c.rotate(90)
            c.drawCentredString(0, 0, ln); c.restoreState()
        else:
            y = H - 260 - (k * 28) % 420
            x0 = 60 + rnd.randint(0, 40)
            line(x0, y, x0 + 420, y)
            c.drawString(x0 + 20, y + 3, ln)

    # Instrument bubbles: circle, letters above loop number, horizontal divider.
    for k, tag in enumerate(spec.instruments):
        func, loop = tag.split("-")
        cx, cy = 620 + (k % 6) * 90, H - 280 - (k // 6) * 95
        c.circle(cx, cy, 18)
        c.line(cx - 18, cy, cx + 18, cy)
        c.setFont("Helvetica", 7)
        c.drawCentredString(cx, cy + 5, func)
        c.drawCentredString(cx, cy - 10, loop)

    # Valves: bow-tie symbol with tag to the right on one line.
    for k, tag in enumerate(spec.valves):
        x, y = 640 + (k % 4) * 120, 200 - (k // 4) * 50
        p = c.beginPath(); p.moveTo(x, y); p.lineTo(x + 16, y + 8); p.lineTo(x + 16, y - 8); p.close()
        c.drawPath(p)
        p = c.beginPath(); p.moveTo(x + 32, y); p.lineTo(x + 16, y + 8); p.lineTo(x + 16, y - 8); p.close()
        c.drawPath(p)
        c.drawString(x + 36, y - 3, tag)

    c.showPage()
    c.save()


def write_raster_pdf(vector_pdf: str | Path, out: str | Path, dpi: int = 150) -> None:
    """Render a vector sheet to an image and wrap it in a PDF, like a scanned drawing."""
    import pypdfium2 as pdfium
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas

    pdf = pdfium.PdfDocument(str(vector_pdf))
    page = pdf[0]
    W, H = page.get_size()
    img = page.render(scale=dpi / 72).to_pil()
    buf = io.BytesIO(); img.save(buf, format="PNG"); buf.seek(0)
    c = canvas.Canvas(str(out), pagesize=(W, H))
    c.drawImage(ImageReader(buf), 0, 0, width=W, height=H)
    c.showPage(); c.save()
    pdf.close()


# ------------------------------------------------------------------------- DXF

def write_dxf(spec: SheetSpec, path: str | Path) -> None:
    """Native-CAD style: valves and equipment as blocks with TAG attributes, bubbles as
    blocks with plain text, line numbers as TEXT along the lines."""
    import ezdxf

    doc = ezdxf.new("R2018")
    msp = doc.modelspace()

    valve = doc.blocks.new("GATE_VALVE")
    valve.add_lwpolyline([(0, 0), (8, 4), (8, -4), (0, 0)])
    valve.add_lwpolyline([(16, 0), (8, 4), (8, -4), (16, 0)])
    valve.add_attdef("TAG", (18, -1.5), dxfattribs={"height": 2.5})

    tank = doc.blocks.new("TANK")
    tank.add_lwpolyline([(0, 0), (40, 0), (40, 50), (0, 50)], close=True)
    tank.add_attdef("TAG", (10, -6), dxfattribs={"height": 3.5})

    for k, tag in enumerate(spec.equipment):
        r = msp.add_blockref("TANK", (20 + 70 * k, 200))
        r.add_auto_attribs({"TAG": tag})

    for k, tag in enumerate(spec.valves):
        r = msp.add_blockref("GATE_VALVE", (300 + 40 * (k % 4), 40 + 20 * (k // 4)))
        r.add_auto_attribs({"TAG": tag})

    for k, tag in enumerate(spec.instruments):
        func, loop = tag.split("-")
        name = f"BUBBLE_{k}"
        b = doc.blocks.new(name)
        b.add_circle((0, 0), 6)
        b.add_line((-6, 0), (6, 0))
        b.add_text(func, height=2.5, dxfattribs={"halign": 1}).set_placement((0, 1.5), align=ezdxf.enums.TextEntityAlignment.MIDDLE_CENTER)
        b.add_text(loop, height=2.5).set_placement((0, -4), align=ezdxf.enums.TextEntityAlignment.MIDDLE_CENTER)
        msp.add_blockref(name, (300 + 30 * (k % 6), 150 - 25 * (k // 6)))

    for k, ln in enumerate(spec.lines):
        y = 120 - 8 * k
        msp.add_line((10, y), (250, y))
        msp.add_text(ln, height=2.5).set_placement((30, y + 1))

    msp.add_text("DWG NO. 100-PID-001 REV 2", height=3).set_placement((300, 5))
    msp.add_text("NOTE 1: ALL DIMENSIONS IN MM", height=2.5).set_placement((10, 5))
    doc.saveas(str(path))


# ------------------------------------------------------------------- plot plan

# Hand-calculated expected lengths for the synthetic plot plan below (metres, before allowances).
# network_m = along rack/trench; branch = off-network run from the tag position to the network.
PLOT_PLAN_EXPECTED = {
    # Pipe: P-101A (60,-15) -> rack y=0 at x=60 (branch 15); along rack to x=160 (100);
    #       TK-102 (160,40) -> nearest is main rack at (160,0) (branch 40).
    "L-001": {"network_m": 100.0, "branch_from_m": 15.0, "branch_to_m": 40.0},
    # Pipe: TK-101 (40,40) -> rack (40,0) branch 40; along rack to tee at x=100 (60), up the
    #       branch rack to y=110 (110); TK-103 (100,125) branch 15. Total network 170.
    "L-002": {"network_m": 170.0, "branch_from_m": 40.0, "branch_to_m": 15.0},
    # Cable: SS-01 label (0,-62) -> trench start (0,-60) branch 2; north 50 to (0,-10);
    #        east to x=60 (60); P-101A (60,-15) branch 5. Network 110.
    "C-001": {"network_m": 110.0, "branch_from_m": 2.0, "branch_to_m": 5.0},
    # Cable: across the 0.2 m CAD gap at x=89.8..90.0: 50 + 170 = 220; MOV-201 (170,-14) branch 4.
    "C-002": {"network_m": 220.0, "branch_from_m": 2.0, "branch_to_m": 4.0},
}


def write_plot_plan_dxf(path: str | Path, unit: str = "m") -> None:
    """Storage-terminal style plot plan. unit 'm' ($INSUNITS 6) or 'mm' ($INSUNITS 4)."""
    import ezdxf

    s = 1000.0 if unit == "mm" else 1.0
    doc = ezdxf.new("R2018")
    doc.header["$INSUNITS"] = 4 if unit == "mm" else 6
    for name in ("PIPERACK", "E-TRENCH", "EQUIPMENT", "TEXT"):
        doc.layers.add(name)
    msp = doc.modelspace()

    def ln(a, b, layer):
        msp.add_line((a[0] * s, a[1] * s), (b[0] * s, b[1] * s), dxfattribs={"layer": layer})

    def label(text, x, y):
        msp.add_text(text, height=2.5 * s, dxfattribs={"layer": "TEXT"}).set_placement(
            (x * s, y * s), align=ezdxf.enums.TextEntityAlignment.MIDDLE_CENTER)

    # Pipe rack: main spine y=0 from x=0 to 200 drawn as one line; branch rack tees in mid-span.
    ln((0, 0), (200, 0), "PIPERACK")
    msp.add_lwpolyline([(100 * s, 0), (100 * s, 110 * s)], dxfattribs={"layer": "PIPERACK"})

    # Cable trench from substation: north, then east in two pieces with a 0.2 m drafting gap.
    ln((0, -60), (0, -10), "E-TRENCH")
    ln((0, -10), (89.8, -10), "E-TRENCH")
    ln((90.0, -10), (180, -10), "E-TRENCH")
    # A detached trench stub far away (drawing error to detect).
    ln((300, -10), (320, -10), "E-TRENCH")

    # Equipment and labels
    for tag, (x, y), r in [("TK-101", (40, 40), 15), ("TK-102", (160, 40), 15), ("TK-103", (100, 125), 10)]:
        msp.add_circle((x * s, y * s), r * s, dxfattribs={"layer": "EQUIPMENT"})
        label(tag, x, y)
    label("P-101A", 60, -15)
    label("SS-01", 0, -62)
    label("MOV-201", 170, -14)
    label("MOV-301", 310, -14)       # only reachable from the detached stub
    doc.saveas(str(path))


def write_plot_plan_routes(path: str | Path) -> None:
    rows = [
        ("L-001", "P-101A", "TK-102", "pipe", '6" PIPE A1A', 1),
        ("L-002", "TK-101", "TK-103", "pipe", '8" PIPE A1A', 1),
        ("C-001", "SS-01", "P-101A", "cable", "CABLE 3CX95 LV", 1),
        ("C-002", "SS-01", "MOV-201", "cable", "CABLE 4CX4 LV", 2),
        ("C-003", "SS-01", "MOV-301", "cable", "CABLE 4CX4 LV", 1),   # disconnected: flagged
        ("C-004", "SS-01", "XV-999", "cable", "CABLE 4CX4 LV", 1),    # not on drawing: flagged
    ]
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["route_id", "from_tag", "to_tag", "network", "item_key", "runs"])
        w.writerows(rows)


PLOT_PLAN_CONFIG = {
    "snap_tolerance_m": 0.5,
    "networks": {
        "pipe": {"layers": ["*RACK*"], "vertical_m_per_end": 0.0, "termination_m_per_end": 0.0,
                 "wastage_pct": 5.0, "max_branch_m": 60.0},
        "cable": {"layers": ["E-TRENCH", "*TRAY*"], "vertical_m_per_end": 3.0,
                  "termination_m_per_end": 1.5, "wastage_pct": 5.0, "max_branch_m": 30.0},
    },
}
