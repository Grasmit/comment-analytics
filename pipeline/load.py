import logging

from sqlalchemy import ARRAY, Text, and_, any_, bindparam, case, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from database.models import Campaign, Comment, Post, Product
from database.session import SessionLocal
from pipeline.base import Run, Step
from pipeline.clean import clean_campaign, clean_comment, clean_post, clean_product
from pipeline.extract import read_delivery
from settings import settings

log = logging.getLogger(__name__)

# PostgreSQL allows 65535 parameters per statement. 1000 comments use about 10000.
BATCH = 1000


def batches(rows):
    for start in range(0, len(rows), BATCH):
        yield rows[start : start + BATCH]


def upsert_products(session: Session, rows: list[dict]) -> int:
    written = 0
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
        written += len(session.execute(stmt.returning(Product.product_id)).all())
    return written


def upsert_campaigns(session: Session, rows: list[dict]) -> int:
    written = 0
    for batch in batches(rows):
        stmt = insert(Campaign).values(batch)
        new = stmt.excluded
        stmt = stmt.on_conflict_do_update(
            index_elements=[Campaign.campaign_id],
            set_={
                # The link stays unless the campaign now points to another product.
                "product_id": case(
                    (Campaign.product_id_raw != new.product_id_raw, None),
                    else_=Campaign.product_id,
                ),
                "product_id_raw": new.product_id_raw,
                "campaign_name": new.campaign_name,
                "start_date": new.start_date,
                "end_date": new.end_date,
                "budget_eur": new.budget_eur,
                "target_age": new.target_age,
            },
            where=or_(
                Campaign.product_id_raw != new.product_id_raw,
                Campaign.campaign_name != new.campaign_name,
                Campaign.start_date.is_distinct_from(new.start_date),
                Campaign.end_date.is_distinct_from(new.end_date),
                Campaign.budget_eur.is_distinct_from(new.budget_eur),
                Campaign.target_age.is_distinct_from(new.target_age),
            ),
        )
        written += len(session.execute(stmt.returning(Campaign.campaign_id)).all())
    return written


def upsert_posts(session: Session, rows: list[dict]) -> int:
    written = 0
    for batch in batches(rows):
        stmt = insert(Post).values(batch)
        new = stmt.excluded
        stmt = stmt.on_conflict_do_update(
            index_elements=[Post.post_id],
            set_={
                "campaign_id": case(
                    (Post.campaign_id_raw != new.campaign_id_raw, None),
                    else_=Post.campaign_id,
                ),
                "campaign_id_raw": new.campaign_id_raw,
                "platform": new.platform,
                "published_at": new.published_at,
                "impressions": new.impressions,
                "likes": new.likes,
            },
            where=or_(
                Post.campaign_id_raw != new.campaign_id_raw,
                Post.platform != new.platform,
                Post.published_at.is_distinct_from(new.published_at),
                Post.impressions.is_distinct_from(new.impressions),
                Post.likes.is_distinct_from(new.likes),
            ),
        )
        written += len(session.execute(stmt.returning(Post.post_id)).all())
    return written


def upsert_comments(session: Session, rows: list[dict], run_id: int) -> dict:
    written = 0
    for batch in batches(rows):
        batch = [{**row, "first_seen_run": run_id, "last_seen_run": run_id} for row in batch]
        stmt = insert(Comment).values(batch)
        new = stmt.excluded
        # first_seen_run is not in the SET list, so it keeps the run that first saw the comment.
        stmt = stmt.on_conflict_do_update(
            index_elements=[Comment.comment_id],
            set_={
                "post_id": case(
                    (Comment.post_id_raw != new.post_id_raw, None),
                    else_=Comment.post_id,
                ),
                "post_id_raw": new.post_id_raw,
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
        written += len(session.execute(stmt.returning(Comment.comment_id)).all())

    # Comments the upsert left alone were still seen in this run.
    ids = [row["comment_id"] for row in rows]
    seen = (
        update(Comment)
        .where(Comment.comment_id == any_(bindparam("ids", ids, type_=ARRAY(Text))))
        .where(Comment.last_seen_run < run_id)
        .values(last_seen_run=run_id)
    )
    unchanged = session.execute(seen).rowcount

    inserted = session.scalar(
        select(func.count()).select_from(Comment).where(Comment.first_seen_run == run_id)
    )
    return {"inserted": inserted, "edited": written - inserted, "unchanged": unchanged}


def link_parents(session: Session) -> dict:
    """Fill the parent link wherever the parent exists now, also for parents that came late."""
    session.execute(
        update(Campaign)
        .where(Campaign.product_id_raw == Product.product_id)
        .where(Campaign.product_id.is_distinct_from(Product.product_id))
        .values(product_id=Product.product_id)
    )
    session.execute(
        update(Post)
        .where(Post.campaign_id_raw == Campaign.campaign_id)
        .where(Post.campaign_id.is_distinct_from(Campaign.campaign_id))
        .values(campaign_id=Campaign.campaign_id)
    )
    session.execute(
        update(Comment)
        .where(Comment.post_id_raw == Post.post_id)
        .where(Comment.post_id.is_distinct_from(Post.post_id))
        .values(post_id=Post.post_id)
    )

    def count_orphans(model, link) -> int:
        return session.scalar(select(func.count()).select_from(model).where(link.is_(None)))

    return {
        "campaigns": count_orphans(Campaign, Campaign.product_id),
        "posts": count_orphans(Post, Post.campaign_id),
        "comments": count_orphans(Comment, Comment.post_id),
    }


def load_delivery(session: Session, results: dict, run_id: int, salt: str) -> dict:
    def rows(table):
        return results[table].rows if table in results else []

    products = [clean_product(r) for r in rows("products")]
    campaigns = [clean_campaign(r) for r in rows("campaigns")]
    posts = [clean_post(r) for r in rows("posts")]
    comments = [clean_comment(r, salt) for r in rows("comments")]

    # Parents first. Links are filled at the end, when every table is written.
    return {
        "products": {"written": upsert_products(session, products)},
        "campaigns": {"written": upsert_campaigns(session, campaigns)},
        "posts": {"written": upsert_posts(session, posts)},
        "comments": upsert_comments(session, comments, run_id),
        "orphans": link_parents(session),
    }


class LoadStep(Step):
    name = "load"

    def run(self, run: Run) -> None:
        results = read_delivery(run.delivery)
        with SessionLocal.begin() as session:
            run.stats["load"] = load_delivery(session, results, run.id, settings.author_hash_salt)
        log.info("run %s: load %s", run.id, run.stats["load"])
