import re
from decimal import Decimal

# German thousands dots: 25.000 is 25000, 1.234.567 is 1234567.
THOUSANDS = re.compile(r"\d{1,3}(\.\d{3})+")
PLAIN = re.compile(r"\d+(\.\d+)?")


def parse_amount(value: str) -> Decimal | None:
    """Non-negative decimal, or None when the text is not a number."""
    value = value.strip()
    if THOUSANDS.fullmatch(value):
        value = value.replace(".", "")
    if not PLAIN.fullmatch(value):
        return None
    return Decimal(value)


def parse_count(value: str) -> int | None:
    """Whole number, or None when the text is not one."""
    amount = parse_amount(value)
    if amount is None or amount != amount.to_integral_value():
        return None
    return int(amount)
