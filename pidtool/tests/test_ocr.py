"""OCR route on a scanned sheet (raster PDF). Skipped if the OCR extra is not installed."""

import pytest

pytest.importorskip("rapidocr_onnxruntime")

from pidtool import score as sc
from pidtool import synthetic as syn
from pidtool.extract.pdf_ocr import repair_variants
from pidtool.extract.pdf_vector import extract_pdf


def test_repair_variants():
    assert repair_variants('12"-CW-1379cS1') == ['12"-CW-1379-CS1']
    assert repair_variants("PT-30001") == []


def test_scanned_sheet_is_read_by_ocr(tmp_path):
    spec = syn.make_spec(seed=1)
    syn.write_answer_key(spec, tmp_path / "key.csv")
    syn.write_pdf(spec, tmp_path / "v.pdf", seed=1)
    syn.write_raster_pdf(tmp_path / "v.pdf", tmp_path / "scan.pdf")
    res = extract_pdf(tmp_path / "scan.pdf")
    assert res.integrity[0].status == "raster"
    assert any("read by OCR" in r for r in res.integrity[0].reasons)
    s = sc.score_tags(sc.read_tag_csv(tmp_path / "key.csv"), sc.tags_from_result(res))
    assert s.overall.precision >= 0.95 and s.overall.recall >= 0.90
    assert all(t.source.method.startswith("pdf-ocr") and t.confidence < 1.0 for t in res.tags)
    off = extract_pdf(tmp_path / "scan.pdf", ocr=False)
    assert off.tags == [] and any("OCR switched off" in r for r in off.integrity[0].reasons)


def test_star_read_as_inch_mark():
    from pidtool.extract.pdf_ocr import _fix_digits
    assert _fix_digits('L-302-20-16*-A1A') == 'L-302-20-16"-A1A'
    assert _fix_digits('L-804-15-2*-(H-1)') == 'L-804-15-2"-(H-1)'
    assert _fix_digits('NOTE*') == 'NOTE*'


def test_ocr_bubble_rows_join_with_wider_tolerance():
    from pidtool.conventions import Conventions
    from pidtool.extract.text_candidates import Word, tags_from_words
    from pidtool.normalize import TagParser
    parser = TagParser(Conventions(loop_number_regex=r"\d{3,6}[A-Z]?(?:-\d{2})?",
                                   valve_function_suffixes=["V", "CV", "SV", "RV"]))
    # OCR boxes hug the glyphs: rows 1.8 glyph heights apart, slightly off centre
    words = [Word("TRV", 10.0, 0.0, 16.0, 2.0), Word("80032", 9.0, 5.6, 18.0, 7.6), Word("02", 12.5, 11.2, 15.5, 13.2)]
    assert [t.tag_number for t in tags_from_words(words, parser, "d", 1, "t")] == []
    got = [t.tag_number for t in tags_from_words(words, parser, "d", 1, "t", stack_tol=1.8)]
    assert got == ["TRV-80032-02"]
