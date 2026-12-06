"""unresolved_links replace *_id_raw columns

Existing rows are kept. Before the raw columns are dropped, each unlinked raw parent id is
normalized (same rule as pipeline/ids.py, with the formats of this date): if the parent
exists, the link is filled (e.g. campaign C07: P1 -> P01); otherwise the id goes to
unresolved_links. A raw id that cannot be normalized is logged and dropped.

Revision ID: 7d2a4f6c1e90
Revises: 3c9e1d5a7b42
Create Date: 2026-12-06 12:00:00.000000

"""
import logging
import re
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '7d2a4f6c1e90'
down_revision: Union[str, Sequence[str], None] = '3c9e1d5a7b42'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

log = logging.getLogger("alembic.runtime.migration")

# child table, child key, link column, raw column, parent table, parent key, parent format
LINKS = [
    ("campaigns", "campaign_id", "product_id", "product_id_raw", "products", "product_id", ("P", 2)),
    ("posts", "post_id", "campaign_id", "campaign_id_raw", "campaigns", "campaign_id", ("C", 2)),
    ("comments", "comment_id", "post_id", "post_id_raw", "posts", "post_id", ("PO", 4)),
]


def _normalize(value: str, prefix: str, width: int) -> str | None:
    match = re.fullmatch(rf"{re.escape(prefix)}(\d+)", value.strip().upper())
    if match is None:
        return None
    number = match.group(1).lstrip("0") or "0"
    return prefix + number.zfill(width) if len(number) <= width else None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table('unresolved_links',
    sa.Column('child_table', sa.Text(), nullable=False),
    sa.Column('child_id', sa.Text(), nullable=False),
    sa.Column('missing_parent_id', sa.Text(), nullable=False),
    sa.Column('noted_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("child_table IN ('campaigns', 'posts', 'comments')", name=op.f('ck_unresolved_links_child_table')),
    sa.PrimaryKeyConstraint('child_table', 'child_id', name=op.f('pk_unresolved_links'))
    )

    conn = op.get_bind()
    for child, key, link, raw, parent, parent_key, (prefix, width) in LINKS:
        rows = conn.execute(sa.text(
            f"SELECT {key}, {raw} FROM {child} WHERE {link} IS NULL AND trim({raw}) <> ''"
        )).all()
        for child_id, raw_value in rows:
            parent_id = _normalize(raw_value, prefix, width)
            if parent_id is None:
                log.warning("%s %s: raw parent id %r cannot be normalized, dropped",
                            child, child_id, raw_value)
                continue
            exists = conn.execute(sa.text(f"SELECT 1 FROM {parent} WHERE {parent_key} = :p"),
                                  {"p": parent_id}).first()
            if exists:
                conn.execute(sa.text(f"UPDATE {child} SET {link} = :p WHERE {key} = :c"),
                             {"p": parent_id, "c": child_id})
            else:
                conn.execute(sa.text(
                    "INSERT INTO unresolved_links (child_table, child_id, missing_parent_id) "
                    "VALUES (:t, :c, :p)"), {"t": child, "c": child_id, "p": parent_id})
        op.drop_column(child, raw)


def downgrade() -> None:
    """Downgrade schema. The raw ids come back as the linked or unresolved id (normalized)."""
    conn = op.get_bind()
    for child, key, link, raw, _parent, _parent_key, _format in LINKS:
        op.add_column(child, sa.Column(raw, sa.Text(), server_default='', nullable=False))
        conn.execute(sa.text(f"UPDATE {child} SET {raw} = {link} WHERE {link} IS NOT NULL"))
        conn.execute(sa.text(
            f"UPDATE {child} SET {raw} = u.missing_parent_id FROM unresolved_links u "
            f"WHERE u.child_table = '{child}' AND u.child_id = {child}.{key}"))
        op.alter_column(child, raw, server_default=None)
    op.drop_table('unresolved_links')
