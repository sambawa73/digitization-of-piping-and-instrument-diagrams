"""End-to-end on synthetic sheets: extraction, integrity routing, serialization."""

import pytest

from pidtool import score as sc
from pidtool import synthetic as syn
from pidtool.extract.dxf import extract_dxf
from pidtool.extract.pdf_vector import extract_pdf
from pidtool.integrity import Status, classify
from pidtool.model import ExtractionResult


@pytest.fixture(scope="module")
def sheets(tmp_path_factory):
    d = tmp_path_factory.mktemp("sheets")
    spec = syn.make_spec(seed=7)
    syn.write_answer_key(spec, d / "key.csv")
    syn.write_pdf(spec, d / "v.pdf", seed=7)
    syn.write_pdf(spec, d / "f.pdf", seed=7, fragment=True)
    syn.write_raster_pdf(d / "v.pdf", d / "s.pdf", dpi=100)
    syn.write_dxf(spec, d / "a.dxf")
    return d, sc.read_tag_csv(d / "key.csv")


@pytest.mark.parametrize("name,extract", [("v.pdf", extract_pdf), ("a.dxf", extract_dxf)])
def test_vector_sources_recover_all_tags(sheets, name, extract):
    d, truth = sheets
    res = extract(d / name)
    s = sc.score_tags(truth, sc.tags_from_result(res))
    assert s.overall.missed == [] and s.overall.extra == [] and s.class_mismatches == []
    assert all(i.status == Status.VECTOR_OK.value for i in res.integrity)


def test_title_block_not_read_as_tags(sheets):
    d, _ = sheets
    numbers = {t.tag_number for t in extract_pdf(d / "v.pdf").tags}
    assert not any("PID" in n for n in numbers)


def test_fragmented_sheet_is_flagged(sheets):
    d, _ = sheets
    res = extract_pdf(d / "f.pdf")
    assert res.integrity[0].status == Status.FRAGMENTED.value
    assert res.integrity[0].reasons


def test_scanned_sheet_is_flagged_raster(sheets):
    """Classification only; reading scans by OCR is covered in test_ocr.py."""
    d, _ = sheets
    res = extract_pdf(d / "s.pdf", ocr=False)
    assert res.integrity[0].status == Status.RASTER.value
    assert res.tags == []


def test_dxf_symbol_counts(sheets):
    d, _ = sheets
    counts = extract_dxf(d / "a.dxf").symbol_counts
    assert counts["GATE_VALVE"] == 8 and counts["TANK"] == 6


def test_result_json_roundtrip(sheets, tmp_path):
    d, _ = sheets
    res = extract_pdf(d / "v.pdf")
    res.save(tmp_path / "r.json")
    back = ExtractionResult.load(tmp_path / "r.json")
    assert [t.tag_number for t in back.tags] == [t.tag_number for t in res.tags]
    assert back.tags[0].source.sheet == 1


def test_integrity_text_as_outlines():
    s = classify("x.pdf", 1, n_words=0, segment_lengths=[5.0] * 3000, image_cover=0.0, diagonal=1500)
    assert s.status == Status.TEXT_AS_OUTLINES.value


def test_integrity_mixed():
    s = classify("x.pdf", 1, n_words=200, segment_lengths=[50.0] * 800, image_cover=0.3, diagonal=1500)
    assert s.status == Status.MIXED.value
