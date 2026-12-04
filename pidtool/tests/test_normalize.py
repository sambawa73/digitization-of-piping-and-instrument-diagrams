import pytest

from pidtool.conventions import Conventions
from pidtool.model import TagClass
from pidtool.normalize import TagParser, normalize_key

P = TagParser()


@pytest.mark.parametrize("raw,number,cls", [
    ("FT-1001", "FT-1001", TagClass.INSTRUMENT),
    ("FT 1001", "FT-1001", TagClass.INSTRUMENT),
    ("ft1001", "FT-1001", TagClass.INSTRUMENT),
    ("10-PT-2001A", "10-PT-2001A", TagClass.INSTRUMENT),
    ("LSHH-1003", "LSHH-1003", TagClass.INSTRUMENT),
    ("XV-1001", "XV-1001", TagClass.VALVE),
    ("PSV-1205", "PSV-1205", TagClass.VALVE),
    ("PCV-1300", "PCV-1300", TagClass.VALVE),
    ("TK-101", "TK-101", TagClass.EQUIPMENT),
    ("P-101A", "P-101A", TagClass.EQUIPMENT),
    ("P-101A/B", "P-101A/B", TagClass.EQUIPMENT),
    ('6"-P-1001-A1A', '6"-P-1001-A1A', TagClass.LINE),
    ("6″-P-1001-A1A", '6"-P-1001-A1A', TagClass.LINE),       # double-prime inch mark
    ('6"–P–1001–A1A', '6"-P-1001-A1A', TagClass.LINE),  # en-dashes
    ('6IN-P-1001-A1A', '6"-P-1001-A1A', TagClass.LINE),
    ("150-HC-1001-B1A-H", "150-HC-1001-B1A-H", TagClass.LINE),
    ('1-1/2"-CW-2001-CS1', '1-1/2"-CW-2001-CS1', TagClass.LINE),
])
def test_parses(raw, number, cls):
    p = P.parse(raw)
    assert p is not None, raw
    assert p.tag_number == number
    assert p.tag_class == cls


@pytest.mark.parametrize("raw", [
    "100-PID-001", "DWG NO. 100-PID-001", "REV 2", "NOTES:", "HOLD 4", "SCALE NTS",
    "1. ALL DIMENSIONS IN MM", "2026-STORAGE", "A1A", "1001", "FT",
])
def test_rejects_non_tags(raw):
    assert P.parse(raw) is None


def test_line_attributes():
    p = P.parse('8"-FO-1205-B1A-H')
    assert p.attributes == {"size": '8"', "service": "FO", "line_no": "1205", "spec": "B1A", "insulation": "H"}


def test_pump_is_not_pressure_transmitter():
    assert P.parse("PT-101").tag_class == TagClass.INSTRUMENT
    assert P.parse("P-101").tag_class == TagClass.EQUIPMENT


def test_project_conventions_override():
    c = Conventions(equipment_prefixes=["TK", "PU"])
    p = TagParser(c)
    assert p.parse("PU-101").tag_class == TagClass.EQUIPMENT
    assert p.parse("P-101") is None   # no longer an equipment prefix on this project


def test_normalize_key():
    assert normalize_key("FT 1001") == normalize_key("FT-1001") == normalize_key("ft1001")


def test_autocad_control_codes_stripped():
    from pidtool.conventions import clean_text
    assert clean_text("%%UTK-100-05") == "TK-100-05"
    assert clean_text("%%uP-801%%u") == "P-801"
    assert clean_text("%%C150") == "Ø150"


def test_three_row_instrument_bubble():
    """PT / 30001 / 04 stacked in one bubble reads as PT-30001-04, not PT-30001."""
    from pidtool.conventions import Conventions
    from pidtool.extract.text_candidates import Word, tags_from_words
    from pidtool.normalize import TagParser
    parser = TagParser(Conventions(loop_number_regex=r"\d{3,6}[A-Z]?(?:-\d{2})?"))
    h = 2.5
    words = [Word("PT", 0.0, 0.0, 3.0, h), Word("30001", -1.5, 3.0, 6.0, 3.0 + h),
             Word("04", 0.0, 6.0, 3.0, 6.0 + h),
             Word("FT", 50.0, 0.0, 53.0, h), Word("1001", 49.0, 3.0, 54.0, 3.0 + h)]   # two-row bubble
    got = sorted(t.tag_number for t in tags_from_words(words, parser, "d", 1, "t"))
    assert got == ["FT-1001", "PT-30001-04"]


def test_shared_suffix_bubble_expands_to_each_tag():
    from pidtool.conventions import Conventions
    from pidtool.extract.text_candidates import Word, expand_shared_suffix, tags_from_words
    from pidtool.normalize import TagParser
    assert expand_shared_suffix("HZS-81100-01/02") == ["HZS-81100-01", "HZS-81100-02"]
    assert expand_shared_suffix("PT-30001-6/7") == ["PT-30001-6", "PT-30001-7"]
    assert expand_shared_suffix('L-100-01-2"-A1A') == ['L-100-01-2"-A1A']
    parser = TagParser(Conventions(loop_number_regex=r"\d{3,6}[A-Z]?(?:-\d{2})?"))
    h = 2.5
    words = [Word("HZS", 0.0, 0.0, 4.5, h), Word("81100", -1.5, 3.0, 6.0, 3.0 + h),
             Word("01/02", -0.5, 6.0, 5.0, 6.0 + h)]
    got = sorted(t.tag_number for t in tags_from_words(words, parser, "d", 1, "t"))
    assert got == ["HZS-81100-01", "HZS-81100-02"]
