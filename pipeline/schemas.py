from typing import Annotated

from pydantic import AfterValidator, BaseModel

from pipeline.ids import normalize_id

# Rows are checked for shape and usable ids only. Other values stay strings:
# parsing dates and numbers belongs to the cleaning step.
#
# Ids are normalized here (see pipeline/ids.py). A row whose own id or parent id cannot be
# normalized fails validation and goes to quarantine. A blank parent id becomes None.

# Fields holding an id. Extract uses this to tell an invalid id from another malformed value.
ID_FIELDS = {"product_id", "campaign_id", "post_id", "comment_id"}


def _own(kind: str):
    def check(value: str) -> str:
        if not value.strip():
            raise ValueError("missing id")
        normalized = normalize_id(kind, value)
        if normalized is None:
            raise ValueError(f"not a {kind} id")
        return normalized

    return AfterValidator(check)


def _parent(kind: str):
    def check(value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        normalized = normalize_id(kind, value)
        if normalized is None:
            raise ValueError(f"not a {kind} id")
        return normalized

    return AfterValidator(check)


class ProductRow(BaseModel):
    product_id: Annotated[str, _own("product")]
    product_name: str
    category: str
    form: str
    active_ingredient: str
    launch_date: str


class CampaignRow(BaseModel):
    campaign_id: Annotated[str, _own("campaign")]
    product_id: Annotated[str | None, _parent("product")]
    campaign_name: str
    start_date: str
    end_date: str
    budget_eur: str
    target_age: str


class PostRow(BaseModel):
    post_id: Annotated[str, _own("post")]
    campaign_id: Annotated[str | None, _parent("campaign")]
    platform: str
    published_at: str
    impressions: str
    likes: str


class CommentRow(BaseModel):
    comment_id: Annotated[str, _own("comment")]
    post_id: Annotated[str | None, _parent("post")]
    author_handle: str
    created_at: str
    edited_at: str
    comment_text: str
    likes: str
