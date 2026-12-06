"""Classify step: keyword net, Jev, band, LLM, final label, for each comment that needs it.

The rules live in banding.py, the SQL in store.py. This file only runs them in order.
"""

import hashlib
import json
import logging
from collections import Counter
from dataclasses import asdict
from pathlib import Path

from database.session import SessionLocal
from pipeline.base import Run, Step
from pipeline.classify import store
from pipeline.classify import llm
from pipeline.classify.banding import LLM_TIER, LlmTier, Thresholds, assign_band, final_label
from pipeline.classify.jev import JevItem, JevScore, JevScreener
from pipeline.classify.keyword_net import LEXICON, KeywordNet
from pipeline.classify.llm import LlmItem, LlmLabeler
from pipeline.classify.store import ToClassify
from prompts import JEV_SIDE_EFFECT_QUESTION, LLM_LABEL_PROMPT
from settings import settings

log = logging.getLogger(__name__)

OUTPUT = Path("output/classified_comments.csv")


class ClassifyStep(Step):
    name = "classify"

    def __init__(self, thresholds: Thresholds, chunk_size: int, config_hash: str,
                 net: KeywordNet, jev: JevScreener, labeler: LlmLabeler,
                 output: Path = OUTPUT) -> None:
        self.thresholds, self.chunk_size, self.config_hash = thresholds, chunk_size, config_hash
        self.net, self.jev, self.llm, self.output = net, jev, labeler, output

    def run(self, run: Run) -> None:
        with SessionLocal() as session:
            todo = store.select_todo(session, self.config_hash)
        log.info("classify: %d comments need a label (config %s)",
                 len(todo), self.config_hash)

        stats = Counter()
        size = self.chunk_size
        for start in range(0, len(todo), size):
            rows = self._classify(todo[start : start + size], run.id, stats)
            with SessionLocal.begin() as session:
                store.save(session, rows)
            log.info("classify: %d of %d done", min(start + size, len(todo)), len(todo))

        with SessionLocal() as session:
            stats["csv_rows"] = store.export_csv(session, self.output)
        run.stats["classify"] = dict(stats)

    def _classify(self, chunk: list[ToClassify], run_id: int, stats: Counter) -> list[dict]:
        hits = {c.comment_id: self.net.find(c.text, c.product_id) for c in chunk}
        scores = self._jev_scores(chunk, stats)

        bands = {}
        for c in chunk:
            score = scores[c.comment_id]
            bands[c.comment_id] = assign_band(
                score.p if score else None, hits[c.comment_id], self.thresholds
            )

        answers = {}
        for tier in LlmTier:
            items = [LlmItem(c.comment_id, c.product, c.text)
                     for c in chunk if LLM_TIER[bands[c.comment_id]] == tier]
            answers |= self.llm.label(items, tier)

        rows = []
        for c in chunk:
            score, band, answer = scores[c.comment_id], bands[c.comment_id], answers[c.comment_id]
            label = final_label(band, score.p if score else None, hits[c.comment_id], answer)
            stats[f"band_{band}"] += 1
            stats["flagged"] += label.side_effect_flag
            stats["llm_failed"] += answer is None
            rows.append({
                "comment_id": c.comment_id,
                "run_id": run_id,
                "text_hash": c.text_hash,
                "product_id": c.product_id,
                "input_text": c.text,
                "jev_score": score.p if score else None,
                "jev_version": score.version if score else None,
                "keyword_hit": hits[c.comment_id],
                "band": band,
                "llm_model": self.llm.model(LLM_TIER[band]),
                "topic": label.topic,
                "sentiment": label.sentiment,
                "side_effect_flag": label.side_effect_flag,
                "flag_source": label.flag_source,
                "reason": label.reason,
                "config_hash": self.config_hash,
            })
        return rows

    def _jev_scores(self, chunk: list[ToClassify], stats: Counter) -> dict[str, JevScore | None]:
        """Reuse earlier scores; ask Jev once per distinct (text, product) for the rest."""
        keys = {(c.text_hash, c.product_id) for c in chunk}
        with SessionLocal() as session:
            known = store.reusable_jev(session, keys)

        missing = {}  # (text_hash, product_id) -> item to send
        for c in chunk:
            key = (c.text_hash, c.product_id)
            if key not in known and key not in missing:
                missing[key] = JevItem(str(len(missing)), c.product, c.text)
        fresh = self.jev.score(list(missing.values()))
        for key, item in missing.items():
            known[key] = fresh[item.key]

        stats["jev_reused"] += len(keys) - len(missing)
        stats["jev_asked"] += len(missing)
        stats["jev_failed"] += sum(score is None for score in fresh.values())
        return {c.comment_id: known[(c.text_hash, c.product_id)] for c in chunk}


def build_classify_step() -> ClassifyStep:
    missing = [name for name, value in (("JEV_API_KEY", settings.jev_api_key),
                                        ("NVIDIA_API_KEY", settings.nvidia_api_key))
               if value is None]
    if missing:
        raise SystemExit(f"classify step needs {', '.join(missing)} in .env")
    return ClassifyStep(
        thresholds=Thresholds(lo=settings.classify_lo, hi=settings.classify_hi),
        chunk_size=settings.classify_chunk_size,
        config_hash=config_hash(),
        net=KeywordNet.from_file(),
        jev=JevScreener(settings.jev_api_key.get_secret_value(),
                        settings.jev_model, settings.jev_concurrency),
        labeler=LlmLabeler(settings.nvidia_api_key.get_secret_value(), settings.llm_concurrency),
    )


def config_hash() -> str:
    """Hash of everything that can change a label. A new hash means: classify again."""
    parts = {
        "thresholds": [settings.classify_lo, settings.classify_hi],
        "jev_model": settings.jev_model,
        "jev_question": JEV_SIDE_EFFECT_QUESTION,
        "llm_prompt": LLM_LABEL_PROMPT,
        "llm_specs": {tier: asdict(spec) for tier, spec in llm.SPECS.items()},
        "lexicon": LEXICON.read_text(encoding="utf-8"),
    }
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()[:16]
