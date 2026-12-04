"""Symbol evidence: a tag beside a drawn symbol is supported; a lone tag is not."""

import ezdxf

from pidtool.evidence import evidence_report_md, evidence_rows
from pidtool.extract.dxf import extract_dxf


def test_symbol_evidence(tmp_path):
    doc = ezdxf.new()
    msp = doc.modelspace()
    gate = doc.blocks.new("GATE_VALVE")
    gate.add_line((-2, -1), (2, 1)); gate.add_line((-2, 1), (2, -1))
    tb = doc.blocks.new("TITLE_BLOCK")
    tb.add_lwpolyline([(0, 0), (400, 0), (400, 280), (0, 280)], close=True)
    msp.add_blockref("GATE_VALVE", (100, 100))
    msp.add_text("HV-101", dxfattribs={"insert": (96, 104), "height": 2.5})     # beside the valve
    msp.add_text("HV-102", dxfattribs={"insert": (300, 50), "height": 2.5})     # nothing near
    msp.add_blockref("TITLE_BLOCK", (290, 40))                                  # too big to count
    for i in range(20):                                                         # body text for height
        msp.add_text(f"NOTE {i}", dxfattribs={"insert": (10, 200 + 5 * i), "height": 2.5})
    doc.saveas(tmp_path / "e.dxf")

    res = extract_dxf(tmp_path / "e.dxf")
    by = {t.tag_number: t for t in res.tags}
    assert by["HV-101"].attributes["symbol"] == "GATE_VALVE"
    assert float(by["HV-101"].attributes["symbol_dist"]) < 6
    assert by["HV-102"].attributes["symbol"] == ""
    md = evidence_report_md(evidence_rows([res]), ["HV"])
    assert "| HV | 2 | 1 | 50.0% | GATE_VALVE (1) |" in md
