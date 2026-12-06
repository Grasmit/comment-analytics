from enum import StrEnum


class Reason(StrEnum):
    """Why a row went to quarantine. The value is what the quarantine table stores."""

    # No usable primary key, so the row cannot be tracked.
    MISSING_ID = "missing_id"
    # Its own id or a parent id cannot be brought into the id format (settings.id_formats).
    INVALID_ID = "invalid_id"
    # Has an id but fails the row schema, for example a row with too few cells.
    MALFORMED_ROW = "malformed_row"
    # Same id, different content, and no edit time to tell which one is newer.
    CONFLICTING_DUPLICATE = "conflicting_duplicate"
    # Same id, an older version of a comment that was edited later.
    SUPERSEDED_BY_EDIT = "superseded_by_edit"
