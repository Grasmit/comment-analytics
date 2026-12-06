"""Id normalization: one fixed format per entity, from settings.id_formats."""

import re

from settings import settings


def normalize_id(kind: str, value: str) -> str | None:
    """The id in its canonical form, or None when it cannot be brought into the format.

    Trim, upper case, then zero-pad the number: "p1 " -> "P01" for prefix P with 2 digits.
    A wrong prefix, a non-digit or a number longer than the width is not fixable.
    """
    prefix, width = settings.id_formats[kind]
    match = re.fullmatch(rf"{re.escape(prefix)}(\d+)", value.strip().upper())
    if match is None:
        return None
    number = match.group(1).lstrip("0") or "0"
    if len(number) > width:
        return None
    return prefix + number.zfill(width)
