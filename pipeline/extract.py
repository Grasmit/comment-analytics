import csv
import json
import logging
from dataclasses import dataclass, field
from pathlib import Path

from pydantic import BaseModel, ValidationError

from database.models import Quarantine
from database.session import SessionLocal
from pipeline.base import Run, Step
from pipeline.reasons import Reason
from pipeline.schemas import CampaignRow, CommentRow, PostRow, ProductRow
from utils.dates import parse_timestamp

log = logging.getLogger(__name__)

# Parents before children. A delivery may hold only some of these files.
FILES = [
    ("products.csv", ProductRow, "product_id"),
    ("campaigns.csv", CampaignRow, "campaign_id"),
    ("posts.csv", PostRow, "post_id"),
    ("comments.csv", CommentRow, "comment_id"),
]


@dataclass
class Reject:
    row_number: int  # data row, the header line is not counted
    raw_row: str
    reason_code: Reason


@dataclass
class FileResult:
    rows: list[BaseModel] = field(default_factory=list)
    rejects: list[Reject] = field(default_factory=list)
    exact_duplicates: int = 0
    input_rows: int = 0
    extra_columns: list[str] = field(default_factory=list)

    def reconciles(self) -> bool:
        return self.input_rows == (
            len(self.rows) + len(self.rejects) + self.exact_duplicates
        )


def _newer(old_raw: dict, new_raw: dict) -> str | None:
    """'old' or 'new' for the row with the later edit, None when it cannot be decided."""
    old = (old_raw.get("edited_at") or "").strip()
    new = (new_raw.get("edited_at") or "").strip()
    if new and not old:
        return "new"
    if old and not new:
        return "old"
    if not (old and new):
        return None
    old_time, new_time = parse_timestamp(old), parse_timestamp(new)
    if old_time is None or new_time is None or old_time == new_time:
        return None
    return "new" if new_time > old_time else "old"


def read_file(path: Path, schema: type[BaseModel], id_column: str) -> FileResult:
    result = FileResult()
    kept: dict[str, tuple[int, dict, BaseModel]] = {}

    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        missing = set(schema.model_fields) - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"{path.name}: missing columns {sorted(missing)}")
        result.extra_columns = [
            c for c in reader.fieldnames if c not in schema.model_fields
        ]
        if result.extra_columns:
            log.warning("%s: columns not stored: %s", path.name, result.extra_columns)

        for number, raw in enumerate(reader, start=1):
            result.input_rows += 1
            try:
                row = schema.model_validate(raw)
            except ValidationError:
                has_id = (raw.get(id_column) or "").strip()
                code = Reason.MALFORMED_ROW if has_id else Reason.MISSING_ID
                result.rejects.append(Reject(number, _as_json(raw), code))
                continue

            key = getattr(row, id_column)
            if key not in kept:
                kept[key] = (number, raw, row)
                continue

            old_number, old_raw, _ = kept[key]
            newer = _newer(old_raw, raw)
            if raw == old_raw:
                result.exact_duplicates += 1
            elif newer == "new":
                result.rejects.append(
                    Reject(old_number, _as_json(old_raw), Reason.SUPERSEDED_BY_EDIT)
                )
                kept[key] = (number, raw, row)
            elif newer == "old":
                result.rejects.append(
                    Reject(number, _as_json(raw), Reason.SUPERSEDED_BY_EDIT)
                )
            else:
                # No usable edit time to decide: keep the first, the other stays in quarantine.
                result.rejects.append(
                    Reject(number, _as_json(raw), Reason.CONFLICTING_DUPLICATE)
                )

    result.rows = [row for _, _, row in kept.values()]
    return result


def read_delivery(delivery: Path) -> dict[str, FileResult]:
    """Valid rows and rejects per file. Reads only, never touches the database."""
    results = {}
    for filename, schema, id_column in FILES:
        path = delivery / filename
        if not path.exists():
            log.info("%s: no %s in this delivery", delivery.name, filename)
            continue
        results[path.stem] = read_file(path, schema, id_column)
    if not results:
        raise FileNotFoundError(f"no known CSV files in {delivery}")
    return results


def _as_json(raw: dict) -> str:
    return json.dumps(raw, ensure_ascii=False)


class ExtractStep(Step):
    name = "extract"

    def run(self, run: Run) -> None:
        results = read_delivery(run.delivery)

        with SessionLocal.begin() as session:
            for table, result in results.items():
                session.add_all(
                    Quarantine(
                        run_id=run.id,
                        source_file=f"{table}.csv",
                        row_number=r.row_number,
                        raw_row=r.raw_row,
                        reason_code=r.reason_code.value,
                    )
                    for r in result.rejects
                )

        run.stats["extract"] = {}
        for table, result in results.items():
            if not result.reconciles():
                raise RuntimeError(f"{table}: input rows do not add up")
            run.stats["extract"][table] = {
                "input": result.input_rows,
                "valid": len(result.rows),
                "quarantined": len(result.rejects),
                "exact_duplicates": result.exact_duplicates,
                "extra_columns": result.extra_columns,
            }
            log.info("run %s: %s %s", run.id, table, run.stats["extract"][table])
