"""Read-only web report: sentiment per campaign, side effects per product next to openFDA,
the list of comments that need human review, and the pipeline runs.

Start: uv run uvicorn web.app:app --reload
"""

from collections import defaultdict
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from database.session import SessionLocal
from web import queries as q

HERE = Path(__file__).parent

app = FastAPI(title="Campaign Comment Insights")
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
templates = Jinja2Templates(directory=HERE / "templates")

FLAG_SOURCES = ["jev", "keyword", "llm", "failsafe"]


@app.get("/")
def overview(request: Request):
    with SessionLocal() as session:
        campaigns = q.rows(session, q.SENTIMENT_PER_CAMPAIGN)
        products = q.rows(session, q.SIDE_EFFECTS_PER_PRODUCT)
        reactions = defaultdict(list)
        for r in q.rows(session, q.REACTIONS):
            reactions[r["active_ingredient"]].append(r)
    return templates.TemplateResponse(request, "overview.html", {
        "campaigns": campaigns, "products": products, "reactions": reactions,
    })


@app.get("/review")
def review(request: Request, product: str | None = None, source: str | None = None):
    product = product or None
    source = source if source in FLAG_SOURCES else None
    with SessionLocal() as session:
        items = q.rows(session, q.FLAGGED, product=product, source=source)
        products = q.rows(session, q.PRODUCTS)
    return templates.TemplateResponse(request, "review.html", {
        "items": items, "products": products, "sources": FLAG_SOURCES,
        "product": product, "source": source,
    })


@app.get("/evaluation")
def evaluation(request: Request):
    with SessionLocal() as session:
        evaluations = q.rows(session, q.EVALUATIONS)
        latest = evaluations[0] if evaluations else None
        items = q.rows(session, q.EVALUATION_ITEMS, evaluation_id=latest["id"]) if latest else []
    return templates.TemplateResponse(request, "evaluation.html", {
        "evaluations": evaluations, "latest": latest, "items": items,
    })


@app.get("/runs")
def runs(request: Request):
    with SessionLocal() as session:
        items = q.rows(session, q.RUNS)
    return templates.TemplateResponse(request, "runs.html", {"runs": items})
