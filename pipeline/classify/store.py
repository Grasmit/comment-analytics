"""All SQL of the classify step."""

import csv
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, aliased

from database.models import Campaign, Classification, Comment, Post, Product
from pipeline.classify.banding import FlagSource
from pipeline.classify.jev import JevScore
from pipeline.clean import normalize_text

CSV_COLUMNS = ["comment_id", "topic", "sentiment", "side_effect_flag", "reason"]


def current():
    """The current label per comment: its newest row. Same rule as the view
    current_classifications (see the migration that created it)."""
    newest = (
        select(Classification)
        .distinct(Classification.comment_id)
        .order_by(Classification.comment_id, Classification.classified_at.desc(),
                  Classification.id.desc())
        .subquery()
    )
    return aliased(Classification, newest)


@dataclass(frozen=True)
class ToClassify:
    comment_id: str
    text_hash: str
    product_id: str | None  # None for orphan comments
    product: str | None  # e.g. "Calmeryn Night (Sleep aid)"
    text: str  # normalized comment text; what the models are sent


def select_todo(session: Session, config_hash: str) -> list[ToClassify]:
    """Comments whose current label is missing or out of date.

    Out of date: the text, the product link or the config changed, or a model failed
    last time (Jev or the LLM gave no answer, so the label is a fail-safe).
    """
    label = current()
    rows = session.execute(
        select(Comment.comment_id, Comment.text_hash, Comment.text_raw,
               Product.product_id, Product.product_name, Product.category)
        .outerjoin(Post, Comment.post_id == Post.post_id)
        .outerjoin(Campaign, Post.campaign_id == Campaign.campaign_id)
        .outerjoin(Product, Campaign.product_id == Product.product_id)
        .outerjoin(label, label.comment_id == Comment.comment_id)
        .where(or_(
            label.id.is_(None),
            label.text_hash != Comment.text_hash,
            label.product_id.is_distinct_from(Product.product_id),
            label.config_hash != config_hash,
            label.flag_source == FlagSource.FAILSAFE,
        ))
        .order_by(Comment.comment_id)
    ).all()
    return [
        ToClassify(
            comment_id=r.comment_id,
            text_hash=r.text_hash,
            product_id=r.product_id,
            product=f"{r.product_name} ({r.category})" if r.product_id else None,
            text=normalize_text(r.text_raw),
        )
        for r in rows
    ]


def reusable_jev(
    session: Session, keys: set[tuple[str, str | None]]
) -> dict[tuple[str, str | None], JevScore]:
    """Newest earlier Jev score per (text_hash, product_id): Jev is not asked twice."""
    rows = session.execute(
        select(Classification.text_hash, Classification.product_id,
               Classification.jev_score, Classification.jev_version)
        .where(Classification.jev_score.is_not(None),
               Classification.text_hash.in_({text_hash for text_hash, _ in keys}))
        .order_by(Classification.id.desc())
    ).all()
    found: dict[tuple[str, str | None], JevScore] = {}
    for r in rows:
        key = (r.text_hash, r.product_id)
        if key in keys and key not in found:
            found[key] = JevScore(p=r.jev_score, version=r.jev_version)
    return found


def save(session: Session, rows: list[dict]) -> None:
    """Add the new rows; being the newest, they are the current labels. Old rows stay."""
    session.add_all(Classification(**row) for row in rows)


def export_csv(session: Session, path: Path) -> int:
    """Write the current label of every comment. Returns the number of rows."""
    label = current()
    rows = session.execute(
        select(*(getattr(label, column) for column in CSV_COLUMNS))
        .order_by(label.comment_id)
    ).all()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.writer(file)
        writer.writerow(CSV_COLUMNS)
        for r in rows:
            # Lower-case true/false, as in raw-data/labelled_sample.csv.
            writer.writerow([r.comment_id, r.topic, r.sentiment,
                             str(r.side_effect_flag).lower(), r.reason])
    return len(rows)
