"""Load the valid rows of a delivery: upsert each table, then fill parent links.

Ids arrive normalized (pipeline/schemas.py). A parent id that does not exist yet is stored
in unresolved_links and the link stays NULL; every run retries those, so a parent that comes
in a later delivery is still linked.
"""

import logging
from dataclasses import dataclass

from sqlalchemy import ARRAY, Text, and_, any_, bindparam, delete, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from database.models import Campaign, Comment, Post, Product, UnresolvedLink
from pipeline.clean import clean_campaign, clean_comment, clean_post, clean_product

log = logging.getLogger(__name__)

# PostgreSQL allows 65535 parameters per statement. 1000 comments use about 10000.
BATCH = 1000


@dataclass(frozen=True)
class Link:
    """A child table's link to its parent."""

    table: str  # as stored in unresolved_links.child_table
    child_id: object  # child primary key column
    link: object  # child foreign key column
    parent_id: object  # parent primary key column


LINKS = [
    Link("campaigns", Campaign.campaign_id, Campaign.product_id, Product.product_id),
    Link("posts", Post.post_id, Post.campaign_id, Campaign.campaign_id),
    Link("comments", Comment.comment_id, Comment.post_id, Post.post_id),
]
LINK_OF = {link.table: link for link in LINKS}


def batches(rows):
    for start in range(0, len(rows), BATCH):
        yield rows[start : start + BATCH]


def _ids(values) -> object:
    return bindparam("ids", list(values), type_=ARRAY(Text), unique=True)


def resolve_links(session: Session, link: Link, rows: list[dict]) -> dict[str, str]:
    """Keep each row's parent id only if that parent exists. Returns {child id: missing
    parent id} for the rest, whose link is set to None."""
    wanted = {row[link.link.key] for row in rows if row[link.link.key] is not None}
    existing = set(session.scalars(select(link.parent_id).where(link.parent_id == any_(_ids(wanted)))))
    missing = {}
    for row in rows:
        parent = row[link.link.key]
        if parent is not None and parent not in existing:
            missing[row[link.child_id.key]] = parent
            row[link.link.key] = None
    return missing


def note_unresolved(session: Session, link: Link, written: list[str], missing: dict[str, str]) -> None:
    """For the rows just written: drop entries whose parent now exists, record the parents
    still missing. Rows the upsert left alone keep their entries."""
    resolved = [child for child in written if child not in missing]
    session.execute(
        delete(UnresolvedLink).where(
            UnresolvedLink.child_table == link.table,
            UnresolvedLink.child_id == any_(_ids(resolved)),
        )
    )
    entries = [{"child_table": link.table, "child_id": child, "missing_parent_id": missing[child]}
               for child in written if child in missing]
    for batch in batches(entries):
        stmt = insert(UnresolvedLink).values(batch)
        session.execute(stmt.on_conflict_do_update(
            index_elements=[UnresolvedLink.child_table, UnresolvedLink.child_id],
            set_={"missing_parent_id": stmt.excluded.missing_parent_id},
            where=UnresolvedLink.missing_parent_id != stmt.excluded.missing_parent_id,
        ))


def upsert_products(session: Session, rows: list[dict]) -> list[str]:
    written = []
    for batch in batches(rows):
        stmt = insert(Product).values(batch)
        new = stmt.excluded
        stmt = stmt.on_conflict_do_update(
            index_elements=[Product.product_id],
            set_={
                "product_name": new.product_name,
                "category": new.category,
                "form": new.form,
                "active_ingredient": new.active_ingredient,
                "launch_date": new.launch_date,
            },
            where=or_(
                Product.product_name.is_distinct_from(new.product_name),
                Product.category.is_distinct_from(new.category),
                Product.form.is_distinct_from(new.form),
                Product.active_ingredient.is_distinct_from(new.active_ingredient),
                Product.launch_date.is_distinct_from(new.launch_date),
            ),
        )
        written += session.scalars(stmt.returning(Product.product_id)).all()
    return written


def upsert_campaigns(session: Session, rows: list[dict]) -> list[str]:
    written = []
    for batch in batches(rows):
        stmt = insert(Campaign).values(batch)
        new = stmt.excluded
        stmt = stmt.on_conflict_do_update(
            index_elements=[Campaign.campaign_id],
            set_={
                "product_id": new.product_id,
                "campaign_name": new.campaign_name,
                "start_date": new.start_date,
                "end_date": new.end_date,
                "budget_eur": new.budget_eur,
                "target_age": new.target_age,
            },
            where=or_(
                Campaign.product_id.is_distinct_from(new.product_id),
                Campaign.campaign_name != new.campaign_name,
                Campaign.start_date.is_distinct_from(new.start_date),
                Campaign.end_date.is_distinct_from(new.end_date),
                Campaign.budget_eur.is_distinct_from(new.budget_eur),
                Campaign.target_age.is_distinct_from(new.target_age),
            ),
        )
        written += session.scalars(stmt.returning(Campaign.campaign_id)).all()
    return written


def upsert_posts(session: Session, rows: list[dict]) -> list[str]:
    written = []
    for batch in batches(rows):
        stmt = insert(Post).values(batch)
        new = stmt.excluded
        stmt = stmt.on_conflict_do_update(
            index_elements=[Post.post_id],
            set_={
                "campaign_id": new.campaign_id,
                "platform": new.platform,
                "published_at": new.published_at,
                "impressions": new.impressions,
                "likes": new.likes,
            },
            where=or_(
                Post.campaign_id.is_distinct_from(new.campaign_id),
                Post.platform != new.platform,
                Post.published_at.is_distinct_from(new.published_at),
                Post.impressions.is_distinct_from(new.impressions),
                Post.likes.is_distinct_from(new.likes),
            ),
        )
        written += session.scalars(stmt.returning(Post.post_id)).all()
    return written


def upsert_comments(session: Session, rows: list[dict], run_id: int) -> tuple[list[str], dict]:
    written = []
    for batch in batches(rows):
        batch = [{**row, "first_seen_run": run_id, "last_seen_run": run_id} for row in batch]
        stmt = insert(Comment).values(batch)
        new = stmt.excluded
        # first_seen_run is not in the SET list, so it keeps the run that first saw the comment.
        stmt = stmt.on_conflict_do_update(
            index_elements=[Comment.comment_id],
            set_={
                "post_id": new.post_id,
                "author_hash": new.author_hash,
                "created_at": new.created_at,
                "edited_at": new.edited_at,
                "text_raw": new.text_raw,
                "text_hash": new.text_hash,
                "likes": new.likes,
                "last_seen_run": new.last_seen_run,
            },
            # Replace a stored comment only with a different text that was edited later.
            where=and_(
                Comment.text_hash != new.text_hash,
                new.edited_at.is_not(None),
                or_(Comment.edited_at.is_(None), new.edited_at > Comment.edited_at),
            ),
        )
        written += session.scalars(stmt.returning(Comment.comment_id)).all()

    # Comments the upsert left alone were still seen in this run.
    seen = (
        update(Comment)
        .where(Comment.comment_id == any_(_ids(row["comment_id"] for row in rows)))
        .where(Comment.last_seen_run < run_id)
        .values(last_seen_run=run_id)
    )
    unchanged = session.execute(seen).rowcount

    inserted = session.scalar(
        select(func.count()).select_from(Comment).where(Comment.first_seen_run == run_id)
    )
    return written, {"inserted": inserted, "edited": len(written) - inserted, "unchanged": unchanged}


def link_late_parents(session: Session) -> int:
    """Fill links whose parent exists now, also parents that came in a later delivery."""
    linked = 0
    for link in LINKS:
        found = (
            select(UnresolvedLink.child_id, UnresolvedLink.missing_parent_id)
            .join_from(UnresolvedLink, link.parent_id.class_,
                       link.parent_id == UnresolvedLink.missing_parent_id)
            .where(UnresolvedLink.child_table == link.table)
        ).subquery()
        linked += session.execute(
            update(link.child_id.class_)
            .where(link.child_id == found.c.child_id)
            .values({link.link.key: found.c.missing_parent_id})
        ).rowcount
        session.execute(
            delete(UnresolvedLink).where(
                UnresolvedLink.child_table == link.table,
                UnresolvedLink.missing_parent_id.in_(select(link.parent_id)),
            )
        )
    return linked


def orphan_counts(session: Session) -> dict:
    return {
        link.table: session.scalar(
            select(func.count()).select_from(link.child_id.class_).where(link.link.is_(None))
        )
        for link in LINKS
    }


def load_delivery(session: Session, results: dict, run_id: int, salt: str) -> dict:
    def rows(table):
        return results[table].rows if table in results else []

    products = [clean_product(r) for r in rows("products")]
    campaigns = [clean_campaign(r) for r in rows("campaigns")]
    posts = [clean_post(r) for r in rows("posts")]
    comments = [clean_comment(r, salt) for r in rows("comments")]

    # Parents first, so a child sees the parents of the same delivery.
    stats = {"products": {"written": len(upsert_products(session, products))}}

    link = LINK_OF["campaigns"]
    missing = resolve_links(session, link, campaigns)
    written = upsert_campaigns(session, campaigns)
    note_unresolved(session, link, written, missing)
    stats["campaigns"] = {"written": len(written)}

    link = LINK_OF["posts"]
    missing = resolve_links(session, link, posts)
    written = upsert_posts(session, posts)
    note_unresolved(session, link, written, missing)
    stats["posts"] = {"written": len(written)}

    link = LINK_OF["comments"]
    missing = resolve_links(session, link, comments)
    written, stats["comments"] = upsert_comments(session, comments, run_id)
    note_unresolved(session, link, written, missing)

    stats["late_links"] = link_late_parents(session)
    stats["orphans"] = orphan_counts(session)
    return stats
