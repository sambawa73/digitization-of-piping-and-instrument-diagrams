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


def test_line_size_spec_difference_is_a_discrepancy_not_a_miss():
    truth = _tags(('L-800-19-2"-(H-3)', "line"), ('L-302-57-4"-A1A', "line"), ('6"-P-1001-A1A', "line"))
    pred = _tags(('L-800-19-2"-(H-1)', "line"), ('L-302-57-3"-A1A', "line"), ('6"-P-1001-B2A', "line"),
                 ('L-999-01-1"-A1A', "line"))
    s = sc.score_tags(truth, pred)
    assert s.overall.matched == 3 and s.overall.missed == []
    assert s.overall.extra == ['L-999-01-1"-A1A']
    assert ('L-800-19-2"-(H-3)', 'L-800-19-2"-(H-1)') in s.line_differs and len(s.line_differs) == 3
    strict = sc.score_tags(truth, pred, line_base_match=False)
    assert strict.overall.matched == 0 and not strict.line_differs
    assert sc.line_base('L-800-19-2"-(H-3)') == sc.line_base('L-800-19-3"-A1A')


def test_misses_split_by_whether_the_drawing_shows_the_number():
    truth = _tags(("PT-300-09-08", "instrument"), ("TE-300-04-04", "instrument"),
                  ('L-940-08-4"-A3A', "line"))
    pred = _tags(("PT-300-09-03", "instrument"))
    s = sc.score_tags(truth, pred)
    texts = ["PT", "30009", "08", "SEAL OIL", 'L-100-01-2"-A1A']
    sc.classify_misses(s, truth, texts)
    assert s.miss_causes == {"PT-300-09-08": "on_drawing", "TE-300-04-04": "not_on_drawing",
                             'L-940-08-4"-A3A': "not_on_drawing"}
    assert "Recall on what the drawings show" in sc.tag_report_md(s)


def test_strict_miss_diagnosis_needs_letters_with_loop():
    truth = _tags(("TE-300-04-03", "instrument"), ("PT-300-09-08", "instrument"), ("FT-500-01-01", "instrument"))
    s = sc.score_tags(truth, {})
    words = [["P-300-04", 0, 0, 2.5],                     # pump label: digits only, no TE
             ["PT", 100, 0, 2.5], ["30009", 99, 3, 2.5], ["08", 100, 6, 2.5],  # bubble rows
             ["FT", 300, 0, 2.5], ["50001", 900, 900, 2.5]]  # letters and digits far apart
    sc.classify_misses(s, truth, [words])
    assert s.miss_causes == {"TE-300-04-03": "not_on_drawing", "PT-300-09-08": "on_drawing",
                             "FT-500-01-01": "not_on_drawing"}


def test_miss_diagnosis_requires_suffix():
    truth = _tags(("HZS-811-00-02", "instrument"), ("PT-300-09-08", "instrument"), ("XS-811-05-02", "instrument"))
    s = sc.score_tags(truth, {})
    words = [["HZS", 0, 0, 2.5], ["81100", -1, 3, 2.5], ["01", 0, 6, 2.5],       # drawn as -01 only
             ["PT", 100, 0, 2.5], ["30009", 99, 3, 2.5], ["08", 100, 6, 2.5],   # really drawn
             ["XS", 300, 0, 2.5], ["81105", 299, 3, 2.5], ["01/02", 300, 6, 2.5]]  # shared bubble
    sc.classify_misses(s, truth, [words])
    assert s.miss_causes == {"HZS-811-00-02": "not_on_drawing", "PT-300-09-08": "on_drawing",
                             "XS-811-05-02": "on_drawing"}
