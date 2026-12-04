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
