"""LLM labeler: topic, sentiment, side-effect flag and reason per comment, from NVIDIA's API.

Two tiers (see banding.LLM_TIER): the cheap model labels bands A, C and C+, the mid model
reads the unsure comments of band B. Several comments go in one request. Every answer is
checked with pydantic; a comment without a valid answer gets None, which banding turns into
a fail-safe flag. Models, batch sizes and concurrency come from settings.py, the prompt from
prompts.py. The request settings per model were tested on each model before use.
"""

import asyncio
import json
import logging
import re
from dataclasses import dataclass, field
from typing import Literal

import openai
from pydantic import BaseModel, ValidationError

from pipeline.classify.banding import LlmAnswer, LlmTier
from prompts import LLM_LABEL_PROMPT
from settings import settings

log = logging.getLogger(__name__)

BASE_URL = "https://integrate.api.nvidia.com/v1"
REASON_MAX = 300  # the prompt asks for 200; longer reasons are cut, not rejected

Topic = Literal["effect", "side_effect", "price_availability", "usage_question", "other", "spam"]
Sentiment = Literal["positive", "neutral", "negative"]


class _Item(BaseModel):
    id: int
    topic: Topic
    sentiment: Sentiment
    side_effect_flag: bool
    reason: str


_SCHEMA = {
    "type": "object",
    "properties": {
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "integer"},
                    "reason": {"type": "string"},
                    "side_effect_flag": {"type": "boolean"},
                    "topic": {"type": "string", "enum": list(Topic.__args__)},
                    "sentiment": {"type": "string", "enum": list(Sentiment.__args__)},
                },
                "required": ["id", "reason", "side_effect_flag", "topic", "sentiment"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["items"],
    "additionalProperties": False,
}


@dataclass(frozen=True)
class ModelSpec:
    model: str
    batch_size: int  # comments per request
    timeout: float  # seconds per request
    body: dict = field(default_factory=dict)  # model-specific request fields


SPECS = {
    # Strict JSON schema works on this model; thinking off keeps it fast.
    LlmTier.CHEAP: ModelSpec(
        model=settings.llm_cheap_model,
        batch_size=settings.llm_cheap_batch_size,
        timeout=120,
        body={
            "temperature": 0,
            "max_tokens": 4096,
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "labels", "schema": _SCHEMA, "strict": True},
            },
            "extra_body": {"chat_template_kwargs": {"enable_thinking": False}},
        },
    ),
    # Reasons before it answers (about 13 s per comment in the smoke test); a forced tool
    # call gives the JSON.
    LlmTier.MID: ModelSpec(
        model=settings.llm_mid_model,
        batch_size=settings.llm_mid_batch_size,
        timeout=600,
        body={
            "temperature": 0,
            "max_tokens": 16384,
            "reasoning_effort": "high",
            "tools": [{"type": "function",
                       "function": {"name": "submit_labels", "parameters": _SCHEMA}}],
            "tool_choice": {"type": "function", "function": {"name": "submit_labels"}},
        },
    ),
}

# These fail every request the same way (bad key, unknown model, bad request). Stop the
# step: otherwise every comment would be flagged by the fail-safe.
FATAL = (
    openai.AuthenticationError,
    openai.PermissionDeniedError,
    openai.NotFoundError,
    openai.BadRequestError,
    openai.UnprocessableEntityError,
)


@dataclass(frozen=True)
class LlmItem:
    key: str  # any id the caller uses to match the result, e.g. comment_id
    product: str | None  # e.g. "Calmeryn Night (Sleep aid)"; None for orphan comments
    text: str


class LlmLabeler:
    def __init__(self, api_key: str, concurrency: int) -> None:
        self._api_key = api_key
        self._concurrency = concurrency

    @staticmethod
    def model(tier: LlmTier) -> str:
        return SPECS[tier].model

    def label(self, items: list[LlmItem], tier: LlmTier) -> dict[str, LlmAnswer | None]:
        """Label every item. None for an item means no valid answer (fail-safe flag)."""
        if not items:
            return {}
        return asyncio.run(self._label_all(items, SPECS[tier]))

    async def _label_all(self, items: list[LlmItem], spec: ModelSpec) -> dict[str, LlmAnswer | None]:
        batches = [items[i : i + spec.batch_size] for i in range(0, len(items), spec.batch_size)]
        limit = asyncio.Semaphore(self._concurrency)
        # The SDK retries 429 (honouring Retry-After), 5xx and timeouts.
        async with openai.AsyncOpenAI(
            api_key=self._api_key, base_url=BASE_URL, max_retries=5, timeout=spec.timeout
        ) as client:

            async def one(batch: list[LlmItem]) -> dict[str, LlmAnswer | None]:
                async with limit:
                    return await _label_batch(client, spec, batch)

            results = await asyncio.gather(*(one(batch) for batch in batches))
        return {key: answer for result in results for key, answer in result.items()}


async def _label_batch(
    client: openai.AsyncOpenAI, spec: ModelSpec, batch: list[LlmItem]
) -> dict[str, LlmAnswer | None]:
    # Short ids 1..n instead of comment ids: fewer tokens, and easy to check.
    comments = [
        {"id": n, "product": item.product or "unknown", "comment": item.text}
        for n, item in enumerate(batch, start=1)
    ]
    messages = [
        {"role": "system", "content": LLM_LABEL_PROMPT},
        {"role": "user",
         "content": f"<comments>{json.dumps(comments, ensure_ascii=False)}</comments>"},
    ]
    answers: dict[int, _Item] = {}
    for attempt in (1, 2):  # one more try when the answer does not parse
        try:
            response = await client.chat.completions.create(
                model=spec.model, messages=messages, stream=False, **spec.body
            )
        except FATAL:
            raise
        except openai.APIError as error:  # includes connection errors and timeouts
            log.warning("%s failed for %d comments after retries: %s",
                        spec.model, len(batch), error)
            break
        # Keep valid answers from both tries.
        answers = _parse(response.choices[0].message, len(batch)) | answers
        if len(answers) == len(batch):
            break
        log.warning("%s answered %d of %d comments (attempt %d)",
                    spec.model, len(answers), len(batch), attempt)

    return {
        item.key: _to_answer(answers[n]) if n in answers else None
        for n, item in enumerate(batch, start=1)
    }


def _parse(message, count: int) -> dict[int, _Item]:
    """Valid answers by id. Invalid items and ids outside 1..count are dropped."""
    if message.tool_calls:
        text = message.tool_calls[0].function.arguments
    else:
        text = re.sub(r"<think>.*?</think>", "", message.content or "", flags=re.DOTALL)
        fenced = re.search(r"```(?:json)?\s*(.*?)```", text, flags=re.DOTALL)
        text = fenced.group(1) if fenced else text
    try:
        raw_items = json.loads(text[text.find("{") : text.rfind("}") + 1])["items"]
    except (json.JSONDecodeError, KeyError, TypeError):
        return {}
    answers: dict[int, _Item] = {}
    for raw in raw_items if isinstance(raw_items, list) else []:
        try:
            item = _Item.model_validate(raw)
        except ValidationError:
            continue  # e.g. a topic outside the six; the comment gets the fail-safe
        if 1 <= item.id <= count and item.id not in answers:
            answers[item.id] = item
    return answers


def _to_answer(item: _Item) -> LlmAnswer:
    return LlmAnswer(
        side_effect_flag=item.side_effect_flag,
        topic=item.topic,
        sentiment=item.sentiment,
        reason=" ".join(item.reason.split())[:REASON_MAX],
    )
