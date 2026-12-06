from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    MetaData,
    Numeric,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    # Fixed constraint names keep Alembic migrations stable and readable.
    metadata = MetaData(
        naming_convention={
            "ix": "ix_%(table_name)s_%(column_0_name)s",
            "uq": "uq_%(table_name)s_%(column_0_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
            "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
            "pk": "pk_%(table_name)s",
        }
    )
    type_annotation_map = {
        str: Text,
        datetime: DateTime(timezone=True),
    }


class Product(Base):
    __tablename__ = "products"

    product_id: Mapped[str] = mapped_column(primary_key=True)
    product_name: Mapped[str]
    category: Mapped[str]
    form: Mapped[str]
    active_ingredient: Mapped[str]
    launch_date: Mapped[date | None]


# For campaigns, posts and comments the parent link is NULL when the parent does not exist
# (yet). The delivered parent id then waits in unresolved_links. Orphan rows are kept.
class Campaign(Base):
    __tablename__ = "campaigns"

    campaign_id: Mapped[str] = mapped_column(primary_key=True)
    product_id: Mapped[str | None] = mapped_column(
        ForeignKey("products.product_id"), index=True
    )
    campaign_name: Mapped[str]
    start_date: Mapped[date | None]
    end_date: Mapped[date | None]
    budget_eur: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    target_age: Mapped[str | None]


class Post(Base):
    __tablename__ = "posts"

    post_id: Mapped[str] = mapped_column(primary_key=True)
    campaign_id: Mapped[str | None] = mapped_column(
        ForeignKey("campaigns.campaign_id"), index=True
    )
    platform: Mapped[str]
    published_at: Mapped[datetime | None]
    impressions: Mapped[int | None]
    likes: Mapped[int | None]


class Comment(Base):
    __tablename__ = "comments"

    comment_id: Mapped[str] = mapped_column(primary_key=True)
    post_id: Mapped[str | None] = mapped_column(ForeignKey("posts.post_id"), index=True)
    author_hash: Mapped[str]  # salted hash; the real handle is never stored
    created_at: Mapped[datetime | None]
    edited_at: Mapped[datetime | None]
    text_raw: Mapped[str]  # exactly as delivered, never modified
    # Hash of the normalized text, used to detect edited comments.
    text_hash: Mapped[str] = mapped_column(index=True)
    likes: Mapped[int | None]
    first_seen_run: Mapped[int] = mapped_column(
        ForeignKey("pipeline_runs.run_id"), index=True
    )
    # Not indexed: it changes on every run, and an index would block in-place (HOT) updates.
    last_seen_run: Mapped[int] = mapped_column(ForeignKey("pipeline_runs.run_id"))


class UnresolvedLink(Base):
    """A delivered parent id that does not exist yet. Each run retries it; once the parent
    exists, the child's link is filled and this row is deleted."""

    __tablename__ = "unresolved_links"
    __table_args__ = (
        CheckConstraint(
            "child_table IN ('campaigns', 'posts', 'comments')", name="child_table"
        ),
    )

    child_table: Mapped[str] = mapped_column(primary_key=True)
    child_id: Mapped[str] = mapped_column(primary_key=True)
    missing_parent_id: Mapped[str]  # normalized, e.g. PO9046
    noted_at: Mapped[datetime] = mapped_column(server_default=func.now())


class IngredientReaction(Base):
    """Top reactions reported to openFDA for an active ingredient. Fetched once, then cached."""

    __tablename__ = "ingredient_reactions"

    active_ingredient: Mapped[str] = mapped_column(primary_key=True)  # as in products
    reaction: Mapped[str] = mapped_column(primary_key=True)  # MedDRA term, e.g. NAUSEA
    openfda_substance: Mapped[str]  # the name searched in openFDA
    report_count: Mapped[int]
    rank: Mapped[int]  # 1 = most reported
    fetched_at: Mapped[datetime] = mapped_column(server_default=func.now())


class Classification(Base):
    """One classification attempt for a comment. Rows are never updated.

    A comment is classified again only when its text, product link or the classify config
    changed, or when the last attempt ended in a fail-safe flag. Older attempts stay as the
    audit trail. The current label is the newest row (classified_at, then id); the view
    current_classifications gives those rows.
    """

    __tablename__ = "classifications"
    __table_args__ = (
        CheckConstraint("band IN ('A', 'B', 'C', 'C+')", name="band"),
        CheckConstraint(
            "topic IN ('effect', 'side_effect', 'price_availability', "
            "'usage_question', 'other', 'spam')",
            name="topic",
        ),
        CheckConstraint("sentiment IN ('positive', 'neutral', 'negative')", name="sentiment"),
        CheckConstraint("jev_score BETWEEN 0 AND 1", name="jev_score"),
        CheckConstraint(
            "flag_source IN ('jev', 'keyword', 'llm', 'failsafe')", name="flag_source"
        ),
        # A flag always names its source, and a source only exists with a flag.
        CheckConstraint(
            "side_effect_flag = (flag_source IS NOT NULL)", name="flag_has_source"
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    comment_id: Mapped[str] = mapped_column(ForeignKey("comments.comment_id"), index=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("pipeline_runs.run_id"), index=True)
    # Copied from comments: with jev_version, finds an earlier Jev score to reuse.
    text_hash: Mapped[str] = mapped_column(index=True)
    # Resolved through post and campaign; NULL for orphan comments.
    product_id: Mapped[str | None] = mapped_column(ForeignKey("products.product_id"))
    input_text: Mapped[str]  # exactly what Jev and the LLM were sent

    # Screener. NULL jev_score means Jev failed; that comment goes to band B.
    jev_score: Mapped[float | None]
    jev_version: Mapped[str | None]  # the version Jev reported, e.g. jev-1.14.0
    keyword_hit: Mapped[str | None]  # the lexicon term that matched, if any
    band: Mapped[str]

    llm_model: Mapped[str]

    # Final label after the safety rules in banding.py; these are the CSV columns.
    # A failed model (no Jev score in band B, or no LLM answer) gives flag_source 'failsafe'.
    topic: Mapped[str]
    sentiment: Mapped[str]
    side_effect_flag: Mapped[bool]
    flag_source: Mapped[str | None]  # who set the flag; NULL when there is no flag
    reason: Mapped[str]

    config_hash: Mapped[str]  # hash of thresholds, lexicon and prompts in use
    classified_at: Mapped[datetime] = mapped_column(server_default=func.now())


class EvaluationRun(Base):
    """One evaluation of the current labels against a hand-labelled file."""

    __tablename__ = "evaluation_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    evaluated_at: Mapped[datetime] = mapped_column(server_default=func.now())
    labels_file: Mapped[str]
    labels_hash: Mapped[str]  # sha256 of the label file: did the gold labels change?
    config_hash: Mapped[str | None]  # of the labels evaluated: did the classify config change?
    n: Mapped[int]  # labelled comments found in the database
    metrics: Mapped[dict] = mapped_column(JSONB)


class EvaluationItem(Base):
    """One labelled comment in one evaluation: a copy of the gold label next to the prediction."""

    __tablename__ = "evaluation_items"

    evaluation_id: Mapped[int] = mapped_column(ForeignKey("evaluation_runs.id"), primary_key=True)
    comment_id: Mapped[str] = mapped_column(ForeignKey("comments.comment_id"), primary_key=True)
    classification_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("classifications.id"))
    gold_topic: Mapped[str]
    gold_sentiment: Mapped[str]
    gold_flag: Mapped[bool]
    pred_topic: Mapped[str]
    pred_sentiment: Mapped[str]
    pred_flag: Mapped[bool]
    band: Mapped[str]
    flag_source: Mapped[str | None]
    jev_score: Mapped[float | None]
    keyword_hit: Mapped[str | None]
    # A false alarm the safety rules ask for (pregnancy, child, dose), not a model error.
    by_design: Mapped[bool]


class PipelineRun(Base):
    __tablename__ = "pipeline_runs"
    __table_args__ = (
        CheckConstraint("status IN ('running', 'succeeded', 'failed')", name="status"),
    )

    run_id: Mapped[int] = mapped_column(primary_key=True)
    delivery_path: Mapped[str]
    status: Mapped[str]
    started_at: Mapped[datetime] = mapped_column(server_default=func.now())
    finished_at: Mapped[datetime | None]
    stats: Mapped[dict] = mapped_column(JSONB, default=dict)  # counts per step


class Quarantine(Base):
    """Source rows that could not be loaded, kept with the reason."""

    __tablename__ = "quarantine"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("pipeline_runs.run_id"), index=True)
    source_file: Mapped[str]
    row_number: Mapped[int]
    raw_row: Mapped[str]
    reason_code: Mapped[str]
