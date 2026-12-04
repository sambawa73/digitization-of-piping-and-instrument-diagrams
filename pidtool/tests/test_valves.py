"""Valve take-off from symbols: named types, learned types, function from tags, tag-only items."""

import ezdxf

from pidtool.extract.dxf import extract_dxf
from pidtool.valves import ValveConfig, type_from_name, valve_takeoff


def _block(doc, name):
    b = doc.blocks.new(name)
    b.add_line((-2, -1), (2, 1))
    b.add_line((-2, 1), (2, -1))


def _sheet(tmp_path):
    doc = ezdxf.new()
    msp = doc.modelspace()
    for n in ("Vball", "Vfly", "Vcheck", "A$C24145FDB", "R-PP013"):
        _block(doc, n)
    t = lambda s, x, y: msp.add_text(s, dxfattribs={"insert": (x, y), "height": 2.5})
    for i in range(20):
        t(f"NOTE {i}", 1000, 1000 + 5 * i)
    # 3 manual ball valves (one tagged HV, two untagged)
    msp.add_blockref("Vball", (0, 0)); t("HV-101", -4, 4)
    msp.add_blockref("Vball", (50, 0))
    msp.add_blockref("Vball", (100, 0))
    # 2 butterfly bodies: one with an MOV tag and actuator block, one manual
    msp.add_blockref("Vfly", (200, 0)); msp.add_blockref("R-PP013", (200, 5)); t("MOV-201", 204, 8)
    msp.add_blockref("Vfly", (300, 0))
    # check valve, tagged
    msp.add_blockref("Vcheck", (400, 0)); t("NRV-301", 396, 4)
    # 6 strainers drawn with an unnamed block, each tagged STR
    for i in range(6):
        msp.add_blockref("A$C24145FDB", (500 + 40 * i, 0)); t(f"STR-40{i}", 496 + 40 * i, 4)
    # a relief valve tagged but drawn as loose lines (no block)
    msp.add_line((800, 0), (804, 4)); t("TRV-501", 796, 6)
    # more MOV tags so the actuator block is learnable (needs 5 tags) -- each with actuator only
    for i in range(5):
        msp.add_blockref("R-PP013", (900 + 40 * i, 5)); t(f"MOV-60{i}", 904 + 40 * i, 8)
    doc.saveas(tmp_path / "v.dxf")
    return extract_dxf(tmp_path / "v.dxf")


def test_type_from_name():
    assert type_from_name("Vball") == "BALL VALVE"
    assert type_from_name("Vfly") == "BUTTERFLY VALVE"
    assert type_from_name("Vknife") == "KNIFE GATE VALVE"
    assert type_from_name("Y") == "STRAINER Y-TYPE"
    assert type_from_name("Flow Arrow") == ""


def test_valve_takeoff(tmp_path):
    res = _sheet(tmp_path)
    v = valve_takeoff([res], ValveConfig())
    tot = dict(v.totals())
    assert tot["MANUAL BALL VALVE"] == 3
    assert tot["MOV BUTTERFLY VALVE"] == 1
    assert tot["MANUAL BUTTERFLY VALVE"] == 1
    assert tot["CHECK VALVE"] == 1
    assert tot["STRAINER"] == 6                                   # learned from STR tags
    assert tot["RELIEF VALVE (tag only, no symbol)"] == 1         # TRV drawn as loose lines
    assert tot["MOV VALVE (no body symbol found)"] == 5           # actuator-only MOVs flagged
    assert v.type_map["A$C24145FDB"] == ("STRAINER", "learned")
    assert v.type_map["R-PP013"][0] == "ACTUATOR (MOV)"
    assert "symbol-based counts" in v.quality["verdict"] or "learning" in v.quality["verdict"]


def test_project_file_overrides_learning(tmp_path):
    res = _sheet(tmp_path)
    v = valve_takeoff([res], ValveConfig(symbol_types={"A$C24145FDB": "STRAINER Y-TYPE"}))
    assert dict(v.totals())["STRAINER Y-TYPE"] == 6


def test_common_block_near_a_few_tags_is_not_learned(tmp_path):
    """A flow arrow drawn everywhere, a few of them near TRV tags, must not become a relief valve."""
    doc = ezdxf.new()
    msp = doc.modelspace()
    _block(doc, "Flow Arrow")
    _block(doc, "A$C99999")
    t = lambda s, x, y: msp.add_text(s, dxfattribs={"insert": (x, y), "height": 2.5})
    for i in range(20):
        t(f"NOTE {i}", 5000, 5000 + 5 * i)
    for i in range(6):                                      # 6 TRV tags with an arrow nearby
        msp.add_blockref("Flow Arrow", (40 * i, 0)); t(f"TRV-10{i}", 40 * i - 4, 4)
    for i in range(100):                                    # and 100 arrows elsewhere
        msp.add_blockref("Flow Arrow", (40 * i, 500))
    for i in range(6):                                      # an unnamed block, 6 of 100 near TRVs
        msp.add_blockref("A$C99999", (40 * i, 1000)); t(f"TRV-20{i}", 40 * i - 4, 1004)
    for i in range(94):
        msp.add_blockref("A$C99999", (40 * i, 2000))
    doc.saveas(tmp_path / "a.dxf")
    v = valve_takeoff([extract_dxf(tmp_path / "a.dxf")])
    assert "Flow Arrow" not in v.type_map and "A$C99999" not in v.type_map
    why = {l.block: l.reason for l in v.learned if not l.accepted}
    assert "not a valve" in why["Flow Arrow"] and "of 100 instances" in why["A$C99999"]


def test_item_map_and_control_valves(tmp_path):
    res = _sheet(tmp_path)
    tot = dict(valve_takeoff([res], ValveConfig(item_map={"BALL VALVE$": "BALL VLV"})).totals())
    assert tot["MANUAL BALL VLV"] == 3 and "MANUAL BALL VALVE" not in tot
    doc = ezdxf.new()
    msp = doc.modelspace()
    _block(doc, "Vglobe")
    msp.add_blockref("Vglobe", (0, 0))
    msp.add_text("FCV-101", dxfattribs={"insert": (-4, 4), "height": 2.5})
    msp.add_text("FCV-102", dxfattribs={"insert": (200, 4), "height": 2.5})   # no body drawn
    doc.saveas(tmp_path / "c.dxf")
    tot = dict(valve_takeoff([extract_dxf(tmp_path / "c.dxf")], ValveConfig()).totals())
    assert tot["FCV VALVE"] == 2
