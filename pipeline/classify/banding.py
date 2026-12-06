"""The safety rules of classification, as pure functions.

The brief's rule: never miss a possible side effect; a false alarm is fine. So:
- Band A (Jev sure), B (Jev unsure or failed) and C+ (keyword hit) are always flagged.
- In band C only the LLM can raise the flag. No model ever removes a flag; only a person does.
- When the LLM fails, the comment is flagged (fail-safe). flag_source is then 'failsafe' in
  every band, so the next run classifies the comment again.
"""

from dataclasses import dataclass
from enum import StrEnum


class Band(StrEnum):
    """Route of a comment. The value is what the classifications table stores."""

    A = "A"  # Jev is sure it is a side effect
    B = "B"  # Jev is unsure, or Jev failed
    C = "C"  # Jev is sure it is not, and no keyword hit
    C_PLUS = "C+"  # Jev is sure it is not, but the keyword net hit


class FlagSource(StrEnum):
    """Who set the flag. The value is what the classifications table stores."""

    JEV = "jev"
    KEYWORD = "keyword"
    LLM = "llm"
    FAILSAFE = "failsafe"


class LlmTier(StrEnum):
    CHEAP = "cheap"  # labels and explains a comment whose flag the rules already decided
    MID = "mid"  # reads the unsure comments of band B


LLM_TIER = {Band.A: LlmTier.CHEAP, Band.B: LlmTier.MID, Band.C: LlmTier.CHEAP, Band.C_PLUS: LlmTier.CHEAP}


@dataclass(frozen=True)
class Thresholds:
    lo: float  # Jev below this: band C or C+
    hi: float  # Jev at or above this: band A

    def __post_init__(self) -> None:
        if not 0 <= self.lo <= self.hi <= 1:
            raise ValueError(f"need 0 <= lo <= hi <= 1, got lo={self.lo}, hi={self.hi}")


@dataclass(frozen=True)
class LlmAnswer:
    side_effect_flag: bool
    topic: str
    sentiment: str
    reason: str


@dataclass(frozen=True)
class Label:
    """The final label: the CSV columns plus who set the flag."""

    topic: str
    sentiment: str
    side_effect_flag: bool
    flag_source: FlagSource | None
    reason: str


def assign_band(jev_score: float | None, keyword_hit: str | None, thresholds: Thresholds) -> Band:
    if jev_score is None:
        return Band.B  # no score is not a "no"
    if jev_score >= thresholds.hi:
        return Band.A
    if jev_score >= thresholds.lo:
        return Band.B
    return Band.C_PLUS if keyword_hit else Band.C


def final_label(
    band: Band,
    jev_score: float | None,
    keyword_hit: str | None,
    llm: LlmAnswer | None,
) -> Label:
    """Combine band and LLM answer. llm is None when the LLM failed."""
    source = _rule_source(band, jev_score)
    if llm is None:
        # The rule's note (if any) still tells the reviewer what else pointed to a side effect.
        note = _why(source, jev_score, keyword_hit) if source not in (None, FlagSource.FAILSAFE) else ""
        return Label(
            topic="side_effect",
            sentiment="neutral",
            side_effect_flag=True,
            flag_source=FlagSource.FAILSAFE,
            reason=f"No LLM answer. {_why(FlagSource.FAILSAFE, jev_score, keyword_hit)} {note}".strip(),
        )

    if source is None and llm.side_effect_flag:
        source = FlagSource.LLM
    flagged = source is not None

    reason = llm.reason
    if flagged and not llm.side_effect_flag:
        # The LLM saw no side effect, but a rule keeps the flag: say why, for the reviewer.
        reason = f"{reason} {_why(source, jev_score, keyword_hit)}"
    return Label(llm.topic, llm.sentiment, flagged, source, reason)


def _rule_source(band: Band, jev_score: float | None) -> FlagSource | None:
    """The flag the band sets before any LLM answer. None: band C, the LLM may raise it."""
    match band:
        case Band.A:
            return FlagSource.JEV
        case Band.B:
            return FlagSource.JEV if jev_score is not None else FlagSource.FAILSAFE
        case Band.C_PLUS:
            return FlagSource.KEYWORD
        case Band.C:
            return None


def _why(source: FlagSource, jev_score: float | None, keyword_hit: str | None) -> str:
    match source:
        case FlagSource.JEV:
            return f"Flagged for review: Jev side-effect probability {jev_score:.2f}."
        case FlagSource.KEYWORD:
            return f"Flagged for review: side-effect keyword '{keyword_hit}'."
        case FlagSource.FAILSAFE:
            return "Flagged for review as a precaution: a model did not answer."
        case FlagSource.LLM:
            return "Flagged for review by the LLM."
