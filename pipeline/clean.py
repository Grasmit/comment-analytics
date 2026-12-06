import hashlib
import hmac
import html
import logging
import re
import unicodedata
from collections.abc import Callable
from typing import TypeVar

import ftfy

from pipeline.schemas import CampaignRow, CommentRow, PostRow, ProductRow
from utils.dates import parse_date, parse_timestamp
from utils.numbers import parse_amount, parse_count

log = logging.getLogger(__name__)

T = TypeVar("T")

PLATFORMS = {
    "youtube": "YouTube",
    "yt": "YouTube",
    "facebook": "Facebook",
    "fb": "Facebook",
    "tiktok": "TikTok",
    "instagram": "Instagram",
    "insta": "Instagram",
    "ig": "Instagram",
}

# An entity still in the text after one decode means it was encoded twice.
LEFTOVER_ENTITY = re.compile(r"&#?\w+;")


def _optional(parse: Callable[[str], T | None], value: str, where: str) -> T | None:
    """Empty stays NULL. Text that cannot be read also becomes NULL, with a warning."""
    value = value.strip()
    if not value:
        return None
    parsed = parse(value)
    if parsed is None:
        log.warning("%s: cannot read %r, stored as NULL", where, value)
    return parsed


def clean_platform(value: str) -> str:
    value = value.strip()
    name = PLATFORMS.get(value.lower())
    if name is None:
        log.warning("unknown platform %r, kept as delivered", value)
        return value
    return name


def normalize_text(text: str) -> str:
    text = html.unescape(text)
    text = ftfy.fix_encoding(text)
    text = unicodedata.normalize("NFC", text)
    return text.strip()


def hash_text(text: str) -> str:
    return hashlib.sha256(normalize_text(text).encode("utf-8")).hexdigest()


def hash_author(handle: str, salt: str) -> str:
    return hmac.new(salt.encode(), handle.strip().encode(), hashlib.sha256).hexdigest()


def clean_product(row: ProductRow) -> dict:
    return {
        "product_id": row.product_id,
        "product_name": row.product_name.strip(),
        "category": row.category.strip(),
        "form": row.form.strip(),
        "active_ingredient": row.active_ingredient.strip(),
        "launch_date": _optional(parse_date, row.launch_date, f"product {row.product_id} launch_date"),
    }


def clean_campaign(row: CampaignRow) -> dict:
    where = f"campaign {row.campaign_id}"
    return {
        "campaign_id": row.campaign_id,
        "product_id_raw": row.product_id.strip(),
        "campaign_name": row.campaign_name.strip(),
        "start_date": _optional(parse_date, row.start_date, f"{where} start_date"),
        "end_date": _optional(parse_date, row.end_date, f"{where} end_date"),
        "budget_eur": _optional(parse_amount, row.budget_eur, f"{where} budget_eur"),
        "target_age": row.target_age.strip() or None,
    }


def clean_post(row: PostRow) -> dict:
    where = f"post {row.post_id}"
    return {
        "post_id": row.post_id,
        "campaign_id_raw": row.campaign_id.strip(),
        "platform": clean_platform(row.platform),
        "published_at": _optional(parse_timestamp, row.published_at, f"{where} published_at"),
        "impressions": _optional(parse_count, row.impressions, f"{where} impressions"),
        "likes": _optional(parse_count, row.likes, f"{where} likes"),
    }


def clean_comment(row: CommentRow, salt: str) -> dict:
    where = f"comment {row.comment_id}"
    if LEFTOVER_ENTITY.search(html.unescape(row.comment_text)):
        log.warning("%s: text may be encoded twice", where)
    return {
        "comment_id": row.comment_id,
        "post_id_raw": row.post_id.strip(),
        "author_hash": hash_author(row.author_handle, salt),
        "created_at": _optional(parse_timestamp, row.created_at, f"{where} created_at"),
        "edited_at": _optional(parse_timestamp, row.edited_at, f"{where} edited_at"),
        "text_raw": row.comment_text,
        "text_hash": hash_text(row.comment_text),
        "likes": _optional(parse_count, row.likes, f"{where} likes"),
    }
