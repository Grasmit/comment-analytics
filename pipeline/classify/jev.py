"""Jev screener: P(side effect) per comment, from TypeSafe's System One API.

One comment per request (Jev has no batch endpoint), several requests at a time.
Model and concurrency come from settings.py, the question from prompts.py.
The SDK retries 429, 529 and 5xx with backoff. Results are not cached here; the classify
store reuses an earlier score with the same text_hash and Jev version.
"""

import asyncio
import logging
from dataclasses import dataclass

from typesafe_sdk import (
    AsyncTypeSafeClient,
    Noul,
    TypeSafeAPIConnectionError,
    TypeSafeAPIError,
    TypeSafeAuthenticationError,
    TypeSafeBadRequestError,
    TypeSafeNotFoundError,
    TypeSafePermissionDeniedError,
    TypeSafeUnprocessableEntityError,
)

from prompts import JEV_SIDE_EFFECT_QUESTION

log = logging.getLogger(__name__)

QUESTION = Noul(instructions=JEV_SIDE_EFFECT_QUESTION)

# These fail every request the same way (bad key, bad request). Stop the step: otherwise
# every comment would land in band B and go to the expensive LLM.
FATAL = (
    TypeSafeAuthenticationError,
    TypeSafePermissionDeniedError,
    TypeSafeBadRequestError,
    TypeSafeNotFoundError,
    TypeSafeUnprocessableEntityError,
)


@dataclass(frozen=True)
class JevItem:
    key: str  # any id the caller uses to match the result, e.g. comment_id
    product: str | None  # e.g. "Calmeryn Night (Sleep aid)"; None for orphan comments
    text: str


@dataclass(frozen=True)
class JevScore:
    p: float  # probability that the comment tells of a side effect
    version: str  # the model that answered, e.g. jev-1.14.0


class JevScreener:
    def __init__(self, api_key: str, model: str, concurrency: int) -> None:
        self._api_key = api_key
        self._model = model
        self._concurrency = concurrency

    def score(self, items: list[JevItem]) -> dict[str, JevScore | None]:
        """Score every item. None for an item means Jev failed for it (it goes to band B)."""
        if not items:
            return {}
        return asyncio.run(self._score_all(items))

    async def _score_all(self, items: list[JevItem]) -> dict[str, JevScore | None]:
        limit = asyncio.Semaphore(self._concurrency)
        async with AsyncTypeSafeClient(api_key=self._api_key, model=self._model) as client:

            async def one(item: JevItem) -> tuple[str, JevScore | None]:
                async with limit:
                    return item.key, await self._score_one(client, item)

            # A FATAL error ends gather; asyncio.run then cancels the remaining requests.
            return dict(await asyncio.gather(*(one(item) for item in items)))

    @staticmethod
    async def _score_one(client: AsyncTypeSafeClient, item: JevItem) -> JevScore | None:
        state = f"Product: {item.product or 'unknown'}\nComment: {item.text}"
        try:
            response = await client.system_one(state=state, questions={"side_effect": QUESTION})
        except FATAL:
            raise
        except (TypeSafeAPIError, TypeSafeAPIConnectionError) as error:
            log.warning("Jev failed for %s after retries: %s", item.key, error)
            return None
        return JevScore(p=response.nouls["side_effect"].noul, version=response.model)
