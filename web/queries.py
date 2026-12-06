"""Every query of the web report. Read-only; each page is one or two queries.

All labels come from the view current_classifications (the newest row per comment).
"""

from sqlalchemy import text
from sqlalchemy.orm import Session

SENTIMENT_PER_CAMPAIGN = text("""
    SELECT coalesce(ca.campaign_id, '-') AS campaign_id,
           coalesce(ca.campaign_name, 'No campaign (unknown post)') AS campaign_name,
           coalesce(pr.product_name, '-') AS product_name,
           count(*) FILTER (WHERE cc.sentiment = 'positive') AS positive,
           count(*) FILTER (WHERE cc.sentiment = 'neutral') AS neutral,
           count(*) FILTER (WHERE cc.sentiment = 'negative') AS negative,
           count(*) AS total
    FROM current_classifications cc
    JOIN comments co ON co.comment_id = cc.comment_id
    LEFT JOIN posts po ON po.post_id = co.post_id
    LEFT JOIN campaigns ca ON ca.campaign_id = po.campaign_id
    LEFT JOIN products pr ON pr.product_id = ca.product_id
    GROUP BY 1, 2, 3
    ORDER BY 1
""")

SIDE_EFFECTS_PER_PRODUCT = text("""
    SELECT p.product_id, p.product_name, p.category, p.active_ingredient,
           count(cc.comment_id) AS comments,
           count(cc.comment_id) FILTER (WHERE cc.side_effect_flag) AS flagged
    FROM products p
    LEFT JOIN current_classifications cc ON cc.product_id = p.product_id
    GROUP BY p.product_id
    ORDER BY p.product_id
""")

REACTIONS = text("""
    SELECT active_ingredient, reaction, report_count, rank
    FROM ingredient_reactions
    ORDER BY active_ingredient, rank
""")

FLAGGED = text("""
    SELECT cc.comment_id, cc.input_text, cc.reason, cc.flag_source, cc.band, cc.jev_score,
           cc.topic, cc.sentiment, cc.classified_at,
           co.created_at, co.post_id, ul.missing_parent_id AS missing_post_id,
           po.platform, ca.campaign_id, ca.campaign_name,
           pr.product_id, pr.product_name
    FROM current_classifications cc
    JOIN comments co ON co.comment_id = cc.comment_id
    LEFT JOIN posts po ON po.post_id = co.post_id
    LEFT JOIN campaigns ca ON ca.campaign_id = po.campaign_id
    LEFT JOIN products pr ON pr.product_id = ca.product_id
    LEFT JOIN unresolved_links ul
           ON ul.child_table = 'comments' AND ul.child_id = co.comment_id
    WHERE cc.side_effect_flag
      AND (CAST(:product AS text) IS NULL OR pr.product_id = :product)
      AND (CAST(:source AS text) IS NULL OR cc.flag_source = :source)
    ORDER BY co.created_at DESC NULLS LAST, cc.comment_id
""")

PRODUCTS = text("SELECT product_id, product_name FROM products ORDER BY product_id")

RUNS = text("""
    SELECT run_id, delivery_path, status, started_at, finished_at, stats
    FROM pipeline_runs
    ORDER BY run_id DESC
""")


EVALUATIONS = text("""
    SELECT id, evaluated_at, labels_file, labels_hash, config_hash, n, metrics
    FROM evaluation_runs
    ORDER BY id DESC
""")

EVALUATION_ITEMS = text("""
    SELECT ei.*, cl.input_text, cl.reason
    FROM evaluation_items ei
    JOIN classifications cl ON cl.id = ei.classification_id
    WHERE ei.evaluation_id = :evaluation_id
    ORDER BY (ei.gold_flag <> ei.pred_flag) DESC, ei.gold_flag DESC, ei.comment_id
""")


def rows(session: Session, query, **params) -> list[dict]:
    return [dict(r._mapping) for r in session.execute(query, params)]
