"""classified_at replaces is_current

The current label of a comment is its newest row: latest classified_at, then highest id.
The view current_classifications gives those rows. llm_flag is dropped: a failed LLM is now
recorded as flag_source 'failsafe'. Existing rows are kept.

Revision ID: 3c9e1d5a7b42
Revises: fb0c7524d217
Create Date: 2026-12-06 03:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '3c9e1d5a7b42'
down_revision: Union[str, Sequence[str], None] = 'fb0c7524d217'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Keep in step with store.current() in pipeline/classify/store.py.
CREATE_VIEW = """
CREATE VIEW current_classifications AS
SELECT DISTINCT ON (comment_id) *
FROM classifications
ORDER BY comment_id, classified_at DESC, id DESC
"""


def upgrade() -> None:
    """Upgrade schema."""
    # A failed LLM answer was llm_flag NULL; from now on it is flag_source 'failsafe'.
    op.execute("UPDATE classifications SET flag_source = 'failsafe' WHERE llm_flag IS NULL")
    op.drop_column('classifications', 'llm_flag')

    op.drop_index('uq_classifications_comment_id_current', table_name='classifications',
                  postgresql_where=sa.text('is_current'))
    op.drop_column('classifications', 'is_current')
    op.alter_column('classifications', 'created_at', new_column_name='classified_at')

    op.drop_constraint(op.f('ck_classifications_jev_p'), 'classifications', type_='check')
    op.alter_column('classifications', 'jev_p', new_column_name='jev_score')
    op.create_check_constraint(op.f('ck_classifications_jev_score'), 'classifications',
                               'jev_score BETWEEN 0 AND 1')

    op.alter_column('classifications', 'id', type_=sa.BigInteger(), existing_type=sa.Integer())
    op.execute("ALTER SEQUENCE classifications_id_seq AS bigint")

    op.execute(CREATE_VIEW)


def downgrade() -> None:
    """Downgrade schema. llm_flag comes back approximate: NULL for fail-safe rows, else the flag."""
    op.execute("DROP VIEW current_classifications")

    op.execute("ALTER SEQUENCE classifications_id_seq AS integer")
    op.alter_column('classifications', 'id', type_=sa.Integer(), existing_type=sa.BigInteger())

    op.drop_constraint(op.f('ck_classifications_jev_score'), 'classifications', type_='check')
    op.alter_column('classifications', 'jev_score', new_column_name='jev_p')
    op.create_check_constraint(op.f('ck_classifications_jev_p'), 'classifications',
                               'jev_p BETWEEN 0 AND 1')

    op.alter_column('classifications', 'classified_at', new_column_name='created_at')
    op.add_column('classifications',
                  sa.Column('is_current', sa.Boolean(), server_default=sa.false(), nullable=False))
    op.execute("""
        UPDATE classifications SET is_current = true
        WHERE id IN (SELECT DISTINCT ON (comment_id) id FROM classifications
                     ORDER BY comment_id, created_at DESC, id DESC)
    """)
    op.alter_column('classifications', 'is_current', server_default=None)
    op.create_index('uq_classifications_comment_id_current', 'classifications', ['comment_id'],
                    unique=True, postgresql_where=sa.text('is_current'))

    op.add_column('classifications', sa.Column('llm_flag', sa.Boolean(), nullable=True))
    op.execute("""
        UPDATE classifications SET llm_flag = side_effect_flag
        WHERE flag_source IS DISTINCT FROM 'failsafe'
    """)
