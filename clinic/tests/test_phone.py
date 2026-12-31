import pytest

from clinic.phone import normalise_kenyan_phone


@pytest.mark.parametrize("raw", ["0712345678", "712345678", "254712345678", "+254712345678", "+254 712-345-678"])
def test_normalises_kenyan_formats(raw):
    assert normalise_kenyan_phone(raw) == "+254712345678"


@pytest.mark.parametrize("raw", ["", "12345", "0812345678", "+1 202 555 0100"])
def test_rejects_invalid(raw):
    with pytest.raises(ValueError):
        normalise_kenyan_phone(raw)
