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
