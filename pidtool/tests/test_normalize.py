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
