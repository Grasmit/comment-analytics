from datetime import datetime, timezone

# Formats found in the deliveries. Day-first and month-first both occur,
# but each has its own separator, so they cannot be confused.
FORMATS = (
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%dT%H:%M:%SZ",
    "%d.%m.%Y %H:%M",
    "%m/%d/%Y %I:%M %p",
)


def parse_timestamp(value: str) -> datetime | None:
    """UTC datetime, or None when the text matches no known format."""
    value = value.strip()
    if value.isdigit():
        try:
            return datetime.fromtimestamp(int(value), tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    for fmt in FORMATS:
        try:
            return datetime.strptime(value, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None
