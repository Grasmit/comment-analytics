from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, MetaData, Numeric, Text, func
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


# For campaigns, posts and comments the parent id is stored twice: *_raw is the
# value as delivered, the foreign key is NULL when the parent does not exist.
# This keeps orphan rows instead of rejecting them.
class Campaign(Base):
    __tablename__ = "campaigns"

    campaign_id: Mapped[str] = mapped_column(primary_key=True)
    product_id: Mapped[str | None] = mapped_column(
        ForeignKey("products.product_id"), index=True
    )
    product_id_raw: Mapped[str]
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
    campaign_id_raw: Mapped[str]
    platform: Mapped[str]
    published_at: Mapped[datetime | None]
    impressions: Mapped[int | None]
    likes: Mapped[int | None]


class Comment(Base):
    __tablename__ = "comments"

    comment_id: Mapped[str] = mapped_column(primary_key=True)
    post_id: Mapped[str | None] = mapped_column(ForeignKey("posts.post_id"), index=True)
    post_id_raw: Mapped[str]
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


class IngredientReaction(Base):
    """Top reactions reported to openFDA for an active ingredient. Fetched once, then cached."""

    __tablename__ = "ingredient_reactions"

    active_ingredient: Mapped[str] = mapped_column(primary_key=True)  # as in products
    reaction: Mapped[str] = mapped_column(primary_key=True)  # MedDRA term, e.g. NAUSEA
    openfda_substance: Mapped[str]  # the name searched in openFDA
    report_count: Mapped[int]
    rank: Mapped[int]  # 1 = most reported
    fetched_at: Mapped[datetime] = mapped_column(server_default=func.now())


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
