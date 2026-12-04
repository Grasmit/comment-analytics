from typing import Annotated

from pydantic import BaseModel, StringConstraints

# Rows are checked for shape and a usable id only. Values stay strings:
# parsing dates and numbers belongs to the cleaning step.
Id = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class ProductRow(BaseModel):
    product_id: Id
    product_name: str
    category: str
    form: str
    active_ingredient: str
    launch_date: str


class CampaignRow(BaseModel):
    campaign_id: Id
    product_id: str
    campaign_name: str
    start_date: str
    end_date: str
    budget_eur: str
    target_age: str


class PostRow(BaseModel):
    post_id: Id
    campaign_id: str
    platform: str
    published_at: str
    impressions: str
    likes: str


class CommentRow(BaseModel):
    comment_id: Id
    post_id: str
    author_handle: str
    created_at: str
    edited_at: str
    comment_text: str
    likes: str
