"""Kenyan phone number normalisation. Patients are identified by phone, so one format matters."""
import re

_KENYAN = re.compile(r"^\+254[17]\d{8}$")


def normalise_kenyan_phone(raw: str) -> str:
    """Return the number as +2547XXXXXXXX / +2541XXXXXXXX, or raise ValueError."""
    digits = re.sub(r"[\s\-()]", "", raw or "")
    if digits.startswith("00"):
        digits = "+" + digits[2:]
    if digits.startswith("0") and len(digits) == 10:
        digits = "+254" + digits[1:]
    elif digits.startswith("254"):
        digits = "+" + digits
    elif len(digits) == 9 and digits[0] in "17":
        digits = "+254" + digits
    if not _KENYAN.match(digits):
        raise ValueError("Enter a valid Kenyan mobile number, e.g. 0712345678 or +254712345678.")
    return digits
