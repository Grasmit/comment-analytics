"""Keyword net: finds side-effect words in a comment. A safety net under Jev, not a classifier.

The word list and its matching rules are in side_effect_lexicon.yaml, next to this file.
"""

import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path

import yaml

LEXICON = Path(__file__).with_name("side_effect_lexicon.yaml")


def _normalize(text: str) -> str:
    # NFKC folds look-alike characters (full-width letters); casefold also maps ß to ss.
    return unicodedata.normalize("NFKC", text).casefold()


def _pattern(term: str) -> str:
    term = re.escape(_normalize(term))
    if term[0].isalnum():
        # Start of a word, then the rest of the word: "nause" also finds "nauseous".
        return rf"(?<!\w){term}\w*"
    return term  # emoji: anywhere


@dataclass(frozen=True)
class _Group:
    name: str
    regex: re.Pattern[str]
    not_for: frozenset[str]


class KeywordNet:
    def __init__(self, groups: dict[str, dict]) -> None:
        self._groups = []
        for name, group in groups.items():
            # Longest first, so "side effect" wins over a shorter term at the same place.
            terms = sorted(group["terms"], key=len, reverse=True)
            regex = re.compile("|".join(_pattern(t) for t in terms))
            self._groups.append(_Group(name, regex, frozenset(group.get("not_for", []))))

    @classmethod
    def from_file(cls, path: Path = LEXICON) -> "KeywordNet":
        with path.open(encoding="utf-8") as file:
            return cls(yaml.safe_load(file)["groups"])

    def find(self, text: str, product_id: str | None) -> str | None:
        """The first side-effect word in the comment, as written there (casefolded), or None.

        product_id None (orphan comment): every group applies.
        """
        normalized = _normalize(text)
        for group in self._groups:
            if product_id in group.not_for:
                continue
            match = group.regex.search(normalized)
            if match:
                return match.group(0)
        return None
