"""ETL step: read the delivery once, quarantine bad rows, clean and load the rest.

Extract (pipeline/extract.py) checks rows and normalizes ids; load (pipeline/load.py) cleans,
upserts and links. Both run in one transaction: a failure leaves the database unchanged.
"""

import logging

from database.session import SessionLocal
from pipeline.base import Run, Step
from pipeline.extract import read_delivery, write_quarantine
from pipeline.load import load_delivery
from settings import settings

log = logging.getLogger(__name__)


class EtlStep(Step):
    name = "etl"

    def run(self, run: Run) -> None:
        results = read_delivery(run.delivery)
        with SessionLocal.begin() as session:
            run.stats["extract"] = write_quarantine(session, results, run.id)
            run.stats["load"] = load_delivery(session, results, run.id, settings.author_hash_salt)
        log.info("run %s: extract %s", run.id, run.stats["extract"])
        log.info("run %s: load %s", run.id, run.stats["load"])
