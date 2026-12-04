"""Legend sheet typing by shape, and the issue diff."""

import ezdxf

from pidtool.cli import main
from pidtool.extract.dxf import extract_dxf
from pidtool.legend import legend_rows, match_blocks, shape_distance, signature


def _bowtie(b, s=1.0, knife=False, ball=False):
    b.add_lwpolyline([(-2 * s, -1 * s), (2 * s, 1 * s), (2 * s, -1 * s), (-2 * s, 1 * s)], close=True)
    if knife:
        b.add_line((0, 0), (0, 3 * s))
    if ball:
        b.add_circle((0, 0), 0.6 * s)


def _arrow(b, s=1.0):
    b.add_lwpolyline([(0, 0), (3 * s, 0)])
    b.add_lwpolyline([(3 * s, 0), (2 * s, 0.6 * s), (2 * s, -0.6 * s)], close=True)


def _legend(tmp_path):
    doc = ezdxf.new()
    msp = doc.modelspace()
    for name, fn, text, y in [("LGate", lambda b: _bowtie(b, 2.2, knife=True), "GATE VALVE (NORMALLY OPEN)", 0),
                              ("LBall", lambda b: _bowtie(b, 2.2, ball=True), "BALL VALVE (NORMALLY OPEN)", -20),
                              ("LArrow", lambda b: _arrow(b, 2.2), "FLOW DIRECTION", -40)]:
        fn(doc.blocks.new(name))
        msp.add_blockref(name, (0, y))
        msp.add_text(text, dxfattribs={"insert": (35, y - 1.3), "height": 2.7})
    doc.saveas(tmp_path / "legend.dxf")
    return doc


def _drawing(tmp_path):
    doc = ezdxf.new()
    msp = doc.modelspace()
    _bowtie(doc.blocks.new("Vknife"), knife=True)      # named knife, legend says gate
    _bowtie(doc.blocks.new("A$C1"), ball=True)         # unnamed ball valve
    _arrow(doc.blocks.new("Flow Arrow"))
    for i in range(4):
        msp.add_blockref("Vknife", (40 * i, 0), dxfattribs={"rotation": 90 * i})
        msp.add_blockref("A$C1", (40 * i, 50))
        msp.add_blockref("Flow Arrow", (40 * i, 100))
    for i in range(20):
        msp.add_text(f"NOTE {i}", dxfattribs={"insert": (500, 6 * i), "height": 2.5})
    doc.saveas(tmp_path / "d.dxf")
    return doc


def test_shape_distance_is_rotation_and_scale_free():
    a, b = ezdxf.new(), ezdxf.new()
    _bowtie(a.blocks.new("x"), 1.0, knife=True)
    _bowtie(b.blocks.new("x"), 3.0, knife=True)
    assert shape_distance(signature(list(a.blocks["x"])), signature(list(b.blocks["x"]))) < 0.01


def test_legend_types_blocks(tmp_path):
    leg, drw = _legend(tmp_path), _drawing(tmp_path)
    rows = legend_rows(leg)
    assert {r.body_type for r, _ in rows} == {"GATE VALVE", "BALL VALVE", ""}
    m = {x.block: x for x in match_blocks(leg, [drw])}
    assert m["Vknife"].accepted and m["Vknife"].body_type == "GATE VALVE"
    assert m["A$C1"].accepted and m["A$C1"].body_type == "BALL VALVE"
    assert not m["Flow Arrow"].accepted


def test_legend_cli_feeds_valves(tmp_path):
    _legend(tmp_path), _drawing(tmp_path)
    cfg = tmp_path / "v.json"
    assert main(["legend", str(tmp_path / "legend.dxf"), "--drawings", str(tmp_path / "d.dxf"), "-o", str(cfg)]) == 0
    extract_dxf(tmp_path / "d.dxf").save(tmp_path / "d.json")
    assert main(["valves", str(tmp_path / "d.json"), "--config", str(cfg), "-o", str(tmp_path / "v")]) == 0
    mto = (tmp_path / "v" / "valves_mto.csv").read_text()
    assert "MANUAL GATE VALVE,nos,4" in mto and "MANUAL BALL VALVE,nos,4" in mto


def test_diff(tmp_path, capsys):
    for name, tags in [("old", ["NRV-100", "NRV-200", "HV-101"]), ("new", ["NRV-100", "HV-101", "HV-102"])]:
        doc = ezdxf.new()
        for i, t in enumerate(tags):
            doc.modelspace().add_text(t, dxfattribs={"insert": (0, 10 * i), "height": 2.5})
        doc.saveas(tmp_path / f"{name}.dxf")
        extract_dxf(tmp_path / f"{name}.dxf").save(tmp_path / f"{name}.json")
    assert main(["diff", "--old", str(tmp_path / "old.json"), "--new", str(tmp_path / "new.json")]) == 0
    out = capsys.readouterr().out
    assert "Tags removed 1, added 1" in out and "NRV-200" in out and "HV-102" in out


def test_name_kept_when_legend_match_not_exact(tmp_path):
    leg = _legend(tmp_path)
    doc = ezdxf.new()
    b = doc.blocks.new("Vglobe")                       # ball-like outline, slightly different
    _bowtie(b, ball=True)
    b.add_line((-0.2, 0), (0.2, 0))
    doc.modelspace().add_blockref("Vglobe", (0, 0))
    m = {x.block: x for x in match_blocks(leg, [doc])}
    assert not m["Vglobe"].accepted and "GLOBE" in m["Vglobe"].reason


def test_reference_tags_not_double_counted(tmp_path):
    from pidtool.valves import ValveConfig, valve_takeoff
    doc = ezdxf.new()
    _bowtie(doc.blocks.new("A$RV"))
    msp = doc.modelspace()
    msp.add_blockref("A$RV", (0, 0))
    msp.add_text("TRV-101", dxfattribs={"insert": (-4, 4), "height": 2.5})
    for i in range(20):
        msp.add_text(f"NOTE {i}", dxfattribs={"insert": (500, 6 * i), "height": 2.5})
    doc.saveas(tmp_path / "home.dxf")
    ref = ezdxf.new()                                  # header sheet listing tags, no symbols
    for i, t in enumerate(["TRV-101", "TRV-202", "TRV-202"]):
        ref.modelspace().add_text(t, dxfattribs={"insert": (0, 40 * i), "height": 2.5})
    ref.saveas(tmp_path / "hdr.dxf")
    ref2 = ezdxf.new()
    ref2.modelspace().add_text("TRV-202", dxfattribs={"insert": (0, 0), "height": 2.5})
    ref2.saveas(tmp_path / "hdr2.dxf")
    v = valve_takeoff([extract_dxf(tmp_path / f) for f in ("home.dxf", "hdr.dxf", "hdr2.dxf")],
                      ValveConfig(symbol_types={"A$RV": "RELIEF VALVE"}))
    tot = dict(v.totals())
    assert tot["RELIEF VALVE"] == 1                                     # the drawn one
    assert tot["RELIEF VALVE (tag only, no symbol)"] == 1               # TRV-202 once
    assert {t for _, t, _ in v.references} == {"TRV-101", "TRV-202"}


def test_diff_by_sheet(tmp_path, capsys):
    for name, tags in [("old", ["NRV-100", "NRV-200"]), ("new", ["NRV-100"])]:
        doc = ezdxf.new()
        for i, t in enumerate(tags):
            doc.modelspace().add_text(t, dxfattribs={"insert": (0, 10 * i), "height": 2.5})
        doc.saveas(tmp_path / f"{name}.dxf")
        extract_dxf(tmp_path / f"{name}.dxf").save(tmp_path / f"{name}.json")
    assert main(["diff", "--by-sheet", "--old", str(tmp_path / "old.json"), "--new", str(tmp_path / "new.json")]) == 0
    assert "Drawing numbers 2" in capsys.readouterr().out
