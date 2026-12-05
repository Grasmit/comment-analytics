from datetime import date, datetime, timezone

# Formats found in the deliveries. Day-first and month-first both occur,
# but each has its own separator, so they cannot be confused.
TIMESTAMP_FORMATS = (
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y-%m-%dT%H:%M:%SZ",
    "%d.%m.%Y %H:%M",
    "%m/%d/%Y %I:%M %p",
)
DATE_FORMATS = ("%Y-%m-%d", "%d.%m.%Y")


def parse_timestamp(value: str) -> datetime | None:
    """UTC datetime, or None when the text matches no known format."""
    value = value.strip()
    if value.isdigit():
        try:
            return datetime.fromtimestamp(int(value), tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    for fmt in TIMESTAMP_FORMATS:
        try:
            return datetime.strptime(value, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def parse_date(value: str) -> date | None:
    """Date without a time, or None when the text matches no known format."""
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(value.strip(), fmt).date()
        except ValueError:
            continue
    return None
