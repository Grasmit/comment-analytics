import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from database.models import PipelineRun
from database.session import SessionLocal

log = logging.getLogger(__name__)


@dataclass
class Run:
    """What a step needs to know about the current run."""

    id: int
    delivery: Path
    stats: dict = field(default_factory=dict)


class Step(ABC):
    """One unit of work. A step knows nothing about the other steps."""

    name: str

    @abstractmethod
    def run(self, run: Run) -> None: ...


class Pipeline:
    def __init__(self, steps: list[Step]):
        self.steps = steps

    def run(self, delivery: Path) -> Run:
        run = self._start(delivery)
        try:
            for step in self.steps:
                log.info("run %s: step %s", run.id, step.name)
                step.run(run)
        except BaseException:  # also Ctrl+C, so an interrupted run is not left "running"
            self._finish(run, "failed")
            raise
        self._finish(run, "succeeded")
        return run

    # The run row is committed on its own so it survives a failing step.
    def _start(self, delivery: Path) -> Run:
        with SessionLocal.begin() as session:
            row = PipelineRun(delivery_path=str(delivery), status="running")
            session.add(row)
            session.flush()
            return Run(id=row.run_id, delivery=delivery)

    def _finish(self, run: Run, status: str) -> None:
        with SessionLocal.begin() as session:
            row = session.get(PipelineRun, run.id)
            row.status = status
            row.finished_at = datetime.now(UTC)
            row.stats = run.stats
        log.info("run %s: %s", run.id, status)
