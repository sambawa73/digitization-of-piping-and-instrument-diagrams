"""Multi-sheet DXF: sheets found from frames (or text gaps), tags kept per sheet, pick command."""

import ezdxf

from pidtool.cli import main, pick_sheets
from pidtool.extract.dxf import extract_dxf
from pidtool.model import ExtractionResult
from pidtool.valves import ValveConfig, valve_takeoff


def _t(msp, s, x, y):
    msp.add_text(s, dxfattribs={"insert": (x, y), "height": 2.5})


def _content(msp, ox, n, rev):
    for i in range(25):
        _t(msp, f"NOTE {i}", ox + 50, 500 - 6 * i)
    # instrument bubble, letters over loop number
    _t(msp, "FT", ox + 300, 300)
    _t(msp, "1001" if n != 2 else "2001", ox + 298, 296)
    msp.add_blockref("Vball", (ox + 400, 300))
    _t(msp, f"HV-{n}01", ox + 396, 304)
    msp.add_blockref("Vball", (ox + 450, 300))
    _t(msp, f"DRG-100-00{n if n < 3 else 1}", ox + 700, 20)
    _t(msp, rev, ox + 820, 20)


def _multi(tmp_path, frames=True):
    doc = ezdxf.new()
    msp = doc.modelspace()
    b = doc.blocks.new("Vball")
    b.add_line((-2, -1), (2, 1))
    b.add_line((-2, 1), (2, -1))
    # three A1-size sheets side by side; sheet 3 is an older issue of sheet 1
    for k, (n, rev) in enumerate([(1, "B"), (2, "B"), (3, "A")]):
        ox = 900 * k
        if frames:
            msp.add_lwpolyline([(ox, 0), (ox + 841, 0), (ox + 841, 594), (ox, 594)], close=True)
            msp.add_lwpolyline([(ox + 10, 10), (ox + 831, 10), (ox + 831, 584), (ox + 10, 584)], close=True)
            msp.add_lwpolyline([(ox + 650, 10), (ox + 831, 10), (ox + 831, 60), (ox + 650, 60)], close=True)
        else:                                    # border drawn as four loose lines
            for p, q in [((0, 0), (841, 0)), ((841, 0), (841, 594)), ((841, 594), (0, 594)), ((0, 594), (0, 0))]:
                msp.add_line((ox + p[0], p[1]), (ox + q[0], q[1]))
        _content(msp, ox, n, rev)
    doc.saveas(tmp_path / "m.dxf")
    return extract_dxf(tmp_path / "m.dxf")


def test_frames_split_sheets(tmp_path):
    res = _multi(tmp_path)
    assert [s["index"] for s in res.sheets] == [1, 2, 3]
    assert [s["label"] for s in res.sheets] == ["DRG-100-001", "DRG-100-002", "DRG-100-001"]
    assert all(s["method"] == "frame" for s in res.sheets)
    assert "A" in res.sheets[2]["title_texts"]
    assert len(res.integrity) == 3
    # the same tag on two sheets is kept once per sheet
    ft = sorted(t.source.sheet for t in res.tags if t.tag_number == "FT-1001")
    assert ft == [1, 3]
    assert all(len(s) == 4 for s in res.symbols) and {s[3] for s in res.symbols} == {1, 2, 3}


def test_gap_fallback(tmp_path):
    res = _multi(tmp_path, frames=False)
    assert len(res.sheets) == 3 and res.sheets[0]["method"] == "gap"


def test_single_sheet_unchanged(tmp_path):
    doc = ezdxf.new()
    msp = doc.modelspace()
    _t(msp, "FT", 0, 4)
    _t(msp, "1001", -2, 0)
    doc.saveas(tmp_path / "s.dxf")
    res = extract_dxf(tmp_path / "s.dxf")
    assert res.sheets == [] and len(res.integrity) == 1
    assert [t.source.sheet for t in res.tags] == [1]


def test_pick_and_valves_per_sheet(tmp_path):
    res = _multi(tmp_path)
    v = valve_takeoff([res], ValveConfig())
    docs = {d for d, _, _ in v.rows}
    assert docs == {"m.dxf [DRG-100-001]", "m.dxf [DRG-100-002]"}
    assert dict(v.totals())["MANUAL BALL VALVE"] == 6
    one = pick_sheets(res, {1, 2})
    assert dict(valve_takeoff([one], ValveConfig()).totals())["MANUAL BALL VALVE"] == 4
    assert all(t.source.sheet in (1, 2) for t in one.tags)


def test_pick_cli(tmp_path, capsys):
    res = _multi(tmp_path)
    res.save(tmp_path / "m.json")
    assert main(["sheets", str(tmp_path / "m.json")]) == 0
    assert "DRG-100-002" in capsys.readouterr().out
    assert main(["pick", str(tmp_path / "m.json"), "--label", "100-002", "-o", str(tmp_path / "p.json")]) == 0
    p = ExtractionResult.load(tmp_path / "p.json")
    assert [s["index"] for s in p.sheets] == [2]
    assert {t.tag_number for t in p.tags} >= {"FT-2001", "HV-201"}


def test_border_block_frames(tmp_path):
    doc = ezdxf.new()
    msp = doc.modelspace()
    b = doc.blocks.new("Vball")
    b.add_line((-2, -1), (2, 1))
    border = doc.blocks.new("A1-BORDER")
    border.add_lwpolyline([(0, 0), (841, 0), (841, 594), (0, 594)], close=True)
    border.add_attdef("DWGNO", (700, 20), dxfattribs={"height": 2.5})
    for k, n in enumerate([1, 2]):
        ox = 841 * k                               # sheets touching, no gap
        ins = msp.add_blockref("A1-BORDER", (ox, 0))
        ins.add_attrib("DWGNO", f"DRG-200-00{n}", (ox + 700, 20), dxfattribs={"height": 2.5})
        for i in range(25):
            _t(msp, f"NOTE {i}", ox + 50, 500 - 6 * i)
    doc.saveas(tmp_path / "b.dxf")
    res = extract_dxf(tmp_path / "b.dxf")
    assert [s["label"] for s in res.sheets] == ["DRG-200-001", "DRG-200-002"]


def test_label_prefers_drawing_number_over_phrases():
    from pidtool.extract.sheets import Frame, sheet_label
    from pidtool.extract.text_candidates import Word
    f = Frame(0, 0, 841, 594)
    ws = [Word("STOP UNLOADING PUMP P-801-31", 600, 560, 700, 562.5),
          Word("PP-801-31", 600, 570, 620, 572.5),
          Word("VOP-502-019-001", 700, 580, 730, 582.5)]
    assert sheet_label(f, ws, "VOP-502-019") == "VOP-502-019-001"


def test_score_by_document(tmp_path):
    from pidtool.cli import main
    (tmp_path / "key.csv").write_text(
        "document,item_key,unit,quantity\n502-019-001,MANUAL BALL VALVE,nos,10\n"
        "502-019-002,MANUAL BALL VALVE,nos,0\n502-019-003,FCV VALVE,nos,2\n")
    (tmp_path / "tool.csv").write_text(
        "document,item_key,quantity,basis\nf.dxf [VOP-502-019-001],MANUAL BALL VALVE,10,symbol\n"
        "f.dxf [VOP-502-019-002],MANUAL BALL VALVE,7,symbol\nf.dxf [VOP-502-019-003],FCV VALVE,1,symbol\n"
        "f.dxf [VOP-502-019-003],FCV VALVE,1,tag only\n")
    from pidtool import score as sc
    s = sc.score_quantities_by_document(sc.read_qty_by_document(tmp_path / "key.csv"),
                                        sc.read_qty_by_document(tmp_path / "tool.csv"))
    assert s.not_populated == [("502-019-002", 7.0)]
    assert len(s.score.within()) == 2
    assert main(["score-qty", "--by-document", "--truth", str(tmp_path / "key.csv"),
                 "--pred", str(tmp_path / "tool.csv")]) == 0
