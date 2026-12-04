"""Plot plan route measurement against hand-calculated lengths."""

import json

import pytest
from shapely.geometry import LineString, Point

from pidtool import score as sc
from pidtool import synthetic as syn
from pidtool.plotplan import load_plot_plan
from pidtool.routes import (NetworkConfig, RouteConfig, RouteNetwork, RouteRequest, measure_routes,
                            mto_rows, write_mto_csv)


def _run(tmp_path, unit="m", cfg_override=None):
    syn.write_plot_plan_dxf(tmp_path / "plot.dxf", unit=unit)
    syn.write_plot_plan_routes(tmp_path / "routes.csv")
    cfg_dict = json.loads(json.dumps(syn.PLOT_PLAN_CONFIG))
    if cfg_override:
        cfg_dict.update(cfg_override)
    (tmp_path / "cfg.json").write_text(json.dumps(cfg_dict))
    cfg = RouteConfig.load(tmp_path / "cfg.json")
    plan = load_plot_plan(tmp_path / "plot.dxf", cfg)
    from pidtool.routes import read_routes
    res = measure_routes(read_routes(tmp_path / "routes.csv"), plan.networks, cfg.networks, plan.locate)
    return {r.request.route_id: r for r in res}, plan, cfg


@pytest.mark.parametrize("unit", ["m", "mm"])
def test_lengths_match_hand_calculation(tmp_path, unit):
    res, plan, _ = _run(tmp_path, unit)
    assert plan.unit_m == (0.001 if unit == "mm" else 1.0)
    for rid, exp in syn.PLOT_PLAN_EXPECTED.items():
        r = res[rid]
        assert r.status == "ok", (rid, r.flags)
        assert r.network_m == pytest.approx(exp["network_m"], abs=0.01)
        assert r.branch_from_m == pytest.approx(exp["branch_from_m"], abs=0.01)
        assert r.branch_to_m == pytest.approx(exp["branch_to_m"], abs=0.01)


def test_allowance_formula(tmp_path):
    res, _, cfg = _run(tmp_path)
    c = cfg.networks["cable"]
    r = res["C-002"]   # 2 runs
    base = 220.0 + 2.0 + 4.0 + 2 * (c.vertical_m_per_end + c.termination_m_per_end)
    assert r.total_m == pytest.approx(base * (1 + c.wastage_pct / 100) * 2, abs=0.01)


def test_problems_are_flagged_not_guessed(tmp_path):
    res, _, _ = _run(tmp_path)
    assert res["C-003"].status == "no_path" and res["C-003"].total_m == 0
    assert res["C-004"].status == "to_not_found"


def test_gap_wider_than_tolerance_breaks_route(tmp_path):
    res, plan, _ = _run(tmp_path, cfg_override={"snap_tolerance_m": 0.1})
    assert res["C-002"].status == "no_path"          # 0.2 m gap no longer bridged
    assert res["C-001"].status == "ok"               # route not crossing the gap still fine
    assert plan.networks["cable"].diagnostics().components == 3


def test_diagnostics(tmp_path):
    _, plan, _ = _run(tmp_path)
    d = plan.networks["cable"].diagnostics()
    assert d.components == 2                          # main trench + detached stub
    assert len(d.bridges) == 1 and d.bridges[0].length_m == pytest.approx(0.2, abs=1e-3)
    assert plan.networks["pipe"].diagnostics().total_length_m == pytest.approx(310.0)


def test_branch_limit_flag():
    net = RouteNetwork("cable", [LineString([(0, 0), (100, 0)])], 0.5)
    cfg = {"cable": NetworkConfig(layers=["*"], max_branch_m=10)}
    pts = {"A": Point(0, 5), "B": Point(100, 25)}
    r = measure_routes([RouteRequest("X", "A", "B", "cable", "C1")], {"cable": net}, cfg, pts.get)[0]
    assert r.status == "ok" and r.network_m == pytest.approx(100.0)
    assert any("B is 25.0 m" in f for f in r.flags)


def test_mto_feeds_quantity_scoring(tmp_path):
    res, _, _ = _run(tmp_path)
    write_mto_csv(list(res.values()), tmp_path / "tool.csv")
    rows = {k: q for k, _, q in mto_rows(list(res.values()))}
    (tmp_path / "key.csv").write_text(
        "item_key,unit,quantity\n"
        f'"6"" PIPE A1A",m,{rows[chr(54) + chr(34) + " PIPE A1A"]}\n'
        f'"8"" PIPE A1A",m,300\n'
        f"CABLE 3CX95 LV,m,{rows['CABLE 3CX95 LV']}\n"
        f"CABLE 4CX4 LV,m,{rows['CABLE 4CX4 LV']}\n", encoding="utf-8")
    s = sc.score_quantities(sc.read_qty_csv(tmp_path / "key.csv"), sc.read_qty_csv(tmp_path / "tool.csv"), 0.05)
    assert [r.item_key for r in s.under()] == ['8" PIPE A1A']
    assert len(s.within()) == 3


def test_tags_from_paper_space_and_nested_blocks(tmp_path):
    """Tank tag written only on the sheet layout (scaled, offset viewport) and a JB tag
    inside a nested block must both be located in model space."""
    import ezdxf
    doc = ezdxf.new(units=6)
    msp = doc.modelspace()
    msp.add_line((0, 0), (200, 0), dxfattribs={"layer": "E-TRENCH"})
    inner = doc.blocks.new("JB_LABEL")
    inner.add_text("JB-501", dxfattribs={"insert": (0, 2), "height": 0.5})
    outer = doc.blocks.new("JB_SYMBOL")
    outer.add_circle((0, 0), 1)
    outer.add_blockref("JB_LABEL", (0, 0))
    msp.add_blockref("JB_SYMBOL", (150, 8))           # JB-501 text lands at (150, 10)
    ps = doc.layouts.get("Layout1")
    # viewport: paper centre (100, 100), 200 x 100 paper units, showing model centre (100, 0)
    # at 1 paper unit = 0.5 m (view height 50 m over 100 paper units)
    ps.add_viewport(center=(100, 100), size=(200, 100), view_center_point=(100, 0), view_height=50)
    ps.add_text("TK-201", dxfattribs={"insert": (40, 120), "height": 2.5})   # -> model (70, 10)
    ps.add_text("DWG-TITLE", dxfattribs={"insert": (300, 10), "height": 2.5})  # outside viewport
    doc.saveas(tmp_path / "pp.dxf")
    (tmp_path / "cfg.json").write_text(json.dumps(
        {"snap_tolerance_m": 0.5, "networks": {"cable": {"layers": ["E-TRENCH"]}}}))
    cfg = RouteConfig.load(tmp_path / "cfg.json")
    plan = load_plot_plan(tmp_path / "pp.dxf", cfg)
    tk, jb = plan.locate("TK-201"), plan.locate("JB-501")
    assert tk is not None and (round(tk.x, 3), round(tk.y, 3)) == (70.0, 10.0)
    assert jb is not None and (round(jb.x, 3), round(jb.y, 3)) == (150.0, 10.0)
    assert plan.locate("DWG-TITLE") is None
    assert plan.sources[next(k for k in plan.sources if "TK" in k)] == "paper"
    r = measure_routes([RouteRequest("C", "TK-201", "JB-501", "cable", "X")],
                       plan.networks, cfg.networks, plan.locate)[0]
    assert r.status == "ok" and r.network_m == pytest.approx(80.0) and r.branch_from_m == pytest.approx(10.0)


def test_part_gap_diagnostics():
    lines = [LineString([(0, 0), (10, 0)]), LineString([(11, 0), (20, 0)]), LineString([(100, 0), (110, 0)])]
    d = RouteNetwork("tray", lines, 0.5).diagnostics()
    assert d.components == 3
    assert d.part_gaps_m == [1.0, 1.0, 80.0]
