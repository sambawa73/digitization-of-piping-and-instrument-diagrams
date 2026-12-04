import pytest

from pidtool import score as sc


def _tags(*pairs):
    return {sc.normalize_key(t): (t, c) for t, c in pairs}


def test_tag_score_counts():
    truth = _tags(("FT-1001", "instrument"), ("PT-1002", "instrument"), ("XV-1001", "valve"), ("TK-101", "equipment"))
    pred = _tags(("FT 1001", "instrument"), ("XV-1001", "instrument"), ("FT-9999", "instrument"), ("HV-0001", "valve"))
    s = sc.score_tags(truth, pred)
    assert s.overall.truth == 4 and s.overall.predicted == 3 and s.overall.matched == 2
    assert s.overall.missed == ["PT-1002", "TK-101"]
    assert s.overall.extra == ["FT-9999"] and s.overall.out_of_scope == ["HV-0001"]
    assert s.overall.precision == pytest.approx(2 / 3)
    assert s.overall.recall == pytest.approx(0.5)
    assert s.class_mismatches == [("XV-1001", "valve", "instrument")]
    inst = s.by_class["instrument"]
    assert inst.truth == 2 and inst.matched == 1 and inst.extra == ["FT-9999"]
    # Found with the wrong class still counts as found for its truth class.
    assert s.by_class["valve"].matched == 1


def test_empty_prediction():
    s = sc.score_tags(_tags(("FT-1001", "instrument")), {})
    assert s.overall.recall == 0 and s.overall.precision == 0 and s.overall.f1 == 0


def test_quantity_score_flags_under_estimate():
    truth = {('6" A1A PIPE', "m"): 100.0, ('4" GATE VALVE', "nos"): 10.0, ("CABLE 4CX16", "m"): 500.0}
    pred = {('6" A1A PIPE', "m"): 103.0, ('4" GATE VALVE', "nos"): 8.0, ("CABLE 4CX16", "m"): 560.0,
            ('2" A1A PIPE', "m"): 12.0}
    s = sc.score_quantities(truth, pred, tolerance=0.05)
    assert [r.item_key for r in s.within()] == ['6" A1A PIPE']
    assert [r.item_key for r in s.under()] == ['4" GATE VALVE']
    outside = {r.item_key for r in s.outside()}
    assert outside == {'4" GATE VALVE', "CABLE 4CX16", '2" A1A PIPE'}
    assert s.totals["m"] == (600.0, 675.0)
    md = sc.qty_report_md(s)
    assert "bid risk" in md and "not in key" in md


def test_tag_csv_roundtrip(tmp_path):
    f = tmp_path / "key.csv"
    f.write_text("tag_number,tag_class\nFT-1001,instrument\nP-101A,\n", encoding="utf-8")
    t = sc.read_tag_csv(f)
    assert t[sc.normalize_key("P-101A")] == ("P-101A", "equipment")   # class inferred


def test_scope_can_be_disabled():
    truth = _tags(("FT-1001", "instrument"))
    pred = _tags(("FT-1001", "instrument"), ("HV-0001", "valve"))
    assert sc.score_tags(truth, pred).overall.precision == 1.0
    assert sc.score_tags(truth, pred, scope_by_prefix=False).overall.precision == 0.5
