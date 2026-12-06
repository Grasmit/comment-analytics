import json
import logging
import urllib.error
import urllib.parse
import urllib.request

from sqlalchemy import select

from database.models import IngredientReaction, Product
from database.session import SessionLocal
from pipeline.base import Run, Step

log = logging.getLogger(__name__)

OPENFDA_EVENTS = "https://api.fda.gov/drug/event.json"

# Active ingredient as delivered -> substance name as openFDA knows it.
OPENFDA_SUBSTANCE = {
    "Diphenhydramine HCl 50 mg": "DIPHENHYDRAMINE HYDROCHLORIDE",
    "Calcium Carbonate 680mg": "CALCIUM CARBONATE",
    "hydrocortisone 1%": "HYDROCORTISONE",
}

# Terms in the top lists that describe how a drug was used, not a reaction.
NOT_A_REACTION = {
    "OFF LABEL USE",
    "DRUG INEFFECTIVE",
    "CONDITION AGGRAVATED",
    "INTENTIONAL PRODUCT USE ISSUE",
    "PRODUCT USE IN UNAPPROVED INDICATION",
    "PRODUCT USE ISSUE",
    "PRODUCT DOSE OMISSION ISSUE",
}

FETCH = 100  # terms asked from openFDA
KEEP = 10  # reactions stored per ingredient


def fetch_reaction_counts(substance: str) -> list[tuple[str, int]]:
    """Most reported reactions for a substance, as (term, report count), highest first."""
    query = urllib.parse.urlencode({
        # .exact matches the whole name and counts whole terms, not single words.
        "search": f'patient.drug.activesubstance.activesubstancename.exact:"{substance}"',
        "count": "patient.reaction.reactionmeddrapt.exact",
        "limit": FETCH,
    })
    request = urllib.request.Request(
        f"{OPENFDA_EVENTS}?{query}", headers={"User-Agent": "comment-insighter"}
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        results = json.load(response)["results"]
    return [(r["term"], r["count"]) for r in results]


def top_reactions(counts: list[tuple[str, int]]) -> list[tuple[str, int]]:
    return [(term, n) for term, n in counts if term not in NOT_A_REACTION][:KEEP]


class EnrichStep(Step):
    """Fetch openFDA reactions for every ingredient that has none stored yet."""

    name = "enrich"

    def run(self, run: Run) -> None:
        with SessionLocal() as session:
            done = select(IngredientReaction.active_ingredient)
            todo = session.scalars(
                select(Product.active_ingredient)
                .where(Product.active_ingredient.not_in(done))
                .distinct()
            ).all()

        fetched, skipped = [], []
        for ingredient in todo:
            substance = OPENFDA_SUBSTANCE.get(ingredient)
            if substance is None:
                log.warning("no openFDA name for %r, add it to OPENFDA_SUBSTANCE", ingredient)
                skipped.append(ingredient)
                continue
            try:
                reactions = top_reactions(fetch_reaction_counts(substance))
            except (urllib.error.URLError, TimeoutError, KeyError, ValueError) as error:
                # Nothing is stored, so the next run tries again.
                log.warning("openFDA failed for %s: %s", substance, error)
                skipped.append(ingredient)
                continue

            with SessionLocal.begin() as session:
                session.add_all(
                    IngredientReaction(
                        active_ingredient=ingredient,
                        reaction=term,
                        openfda_substance=substance,
                        report_count=count,
                        rank=rank,
                    )
                    for rank, (term, count) in enumerate(reactions, start=1)
                )
            fetched.append(ingredient)

        run.stats["enrich"] = {"fetched": fetched, "skipped": skipped}
        log.info("run %s: enrich %s", run.id, run.stats["enrich"])
