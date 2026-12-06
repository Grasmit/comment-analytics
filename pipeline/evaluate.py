"""Evaluate the current labels against a hand-labelled file (raw-data/labelled_sample.csv).

Each evaluation adds one evaluation_runs row with the metrics and one evaluation_items row per
labelled comment, with a copy of the gold label. Run: uv run python main.py --evaluate FILE

The side-effect flag is measured for the final flag and for two layers on their own: Jev
(score at or above classify_lo, or no score) and the keyword net. The LLM's own verdict is not
stored, so it has no layer row. With few positives every rate is uncertain, so each comes with
a 95% Wilson interval.
"""

import csv
import hashlib
import logging
import math
from collections import Counter
from pathlib import Path

import yaml
from sqlalchemy import text
from sqlalchemy.orm import Session

from database.models import EvaluationItem, EvaluationRun
from database.session import SessionLocal
from pipeline.classify.keyword_net import LEXICON, KeywordNet
from settings import settings

log = logging.getLogger(__name__)

CURRENT = text("""
    SELECT id, comment_id, input_text, topic, sentiment, side_effect_flag, band,
           flag_source, jev_score, keyword_hit, config_hash
    FROM current_classifications WHERE comment_id = ANY(:ids)
""")


def wilson(k: int, n: int, z: float = 1.96) -> list[float] | None:
    """95% Wilson score interval for k successes in n trials."""
    if n == 0:
        return None
    p = k / n
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return [round(centre - half, 3), round(centre + half, 3)]


def flag_metrics(gold: list[bool], pred: list[bool]) -> dict:
    tp = sum(g and p for g, p in zip(gold, pred))
    fp = sum(p and not g for g, p in zip(gold, pred))
    fn = sum(g and not p for g, p in zip(gold, pred))
    tn = sum(not g and not p for g, p in zip(gold, pred))
    recall = tp / (tp + fn) if tp + fn else None
    precision = tp / (tp + fp) if tp + fp else None
    f1 = (2 * precision * recall / (precision + recall)
          if precision and recall else None)
    return {
        "tp": tp, "fp": fp, "fn": fn, "tn": tn,
        "recall": recall, "recall_ci": wilson(tp, tp + fn),
        "precision": precision, "precision_ci": wilson(tp, tp + fp),
        "f1": f1,
    }


def label_metrics(gold: list[str], pred: list[str]) -> dict:
    correct = sum(g == p for g, p in zip(gold, pred))
    confusion = Counter(f"{g}|{p}" for g, p in zip(gold, pred))
    return {"accuracy": correct / len(gold), "accuracy_ci": wilson(correct, len(gold)),
            "correct": correct, "confusion": dict(confusion)}


def _special_situations() -> KeywordNet:
    with LEXICON.open(encoding="utf-8") as file:
        groups = yaml.safe_load(file)["groups"]
    return KeywordNet({"special_situations": groups["special_situations"]})


def evaluate(session: Session, labels_file: Path) -> EvaluationRun:
    raw = labels_file.read_bytes()
    with labels_file.open(encoding="utf-8-sig", newline="") as file:
        gold = {row["comment_id"].strip(): row for row in csv.DictReader(file)}

    found = {r.comment_id: r for r in session.execute(CURRENT, {"ids": list(gold)})}
    missing = sorted(set(gold) - set(found))
    if missing:
        log.warning("evaluate: %d labelled comments have no label yet: %s", len(missing), missing)

    special = _special_situations()
    items = []
    for comment_id in sorted(found):
        g, p = gold[comment_id], found[comment_id]
        gold_flag = g["side_effect_flag"].strip().lower() == "true"
        items.append(EvaluationItem(
            comment_id=comment_id, classification_id=p.id,
            gold_topic=g["topic"].strip(), gold_sentiment=g["sentiment"].strip(), gold_flag=gold_flag,
            pred_topic=p.topic, pred_sentiment=p.sentiment, pred_flag=p.side_effect_flag,
            band=p.band, flag_source=p.flag_source, jev_score=p.jev_score,
            keyword_hit=p.keyword_hit,
            by_design=(p.side_effect_flag and not gold_flag
                       and special.find(p.input_text, None) is not None),
        ))

    gold_flags = [i.gold_flag for i in items]
    jev_flags = [i.jev_score is None or i.jev_score >= settings.classify_lo for i in items]
    metrics = {
        "side_effect_flag": flag_metrics(gold_flags, [i.pred_flag for i in items]),
        "layers": {
            "jev": flag_metrics(gold_flags, jev_flags),
            "keyword": flag_metrics(gold_flags, [i.keyword_hit is not None for i in items]),
            "final": flag_metrics(gold_flags, [i.pred_flag for i in items]),
        },
        "topic": label_metrics([i.gold_topic for i in items], [i.pred_topic for i in items]),
        "sentiment": label_metrics([i.gold_sentiment for i in items],
                                   [i.pred_sentiment for i in items]),
        "false_alarms_by_design": sum(i.by_design for i in items),
        "missing": missing,
        "thresholds": [settings.classify_lo, settings.classify_hi],
    }
    configs = {found[c].config_hash for c in found}
    run = EvaluationRun(
        labels_file=str(labels_file), labels_hash=hashlib.sha256(raw).hexdigest(),
        config_hash=configs.pop() if len(configs) == 1 else None,
        n=len(items), metrics=metrics,
    )
    session.add(run)
    session.flush()
    for item in items:
        item.evaluation_id = run.id
    session.add_all(items)
    return run


def run_evaluation(labels_file: Path) -> None:
    with SessionLocal.begin() as session:
        run = evaluate(session, labels_file)
        flag = run.metrics["side_effect_flag"]
        log.info("evaluation %s: n=%d, flag recall %s %s, precision %s, topic accuracy %.2f, "
                 "sentiment accuracy %.2f", run.id, run.n, flag["recall"], flag["recall_ci"],
                 flag["precision"], run.metrics["topic"]["accuracy"],
                 run.metrics["sentiment"]["accuracy"])
