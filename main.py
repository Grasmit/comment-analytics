import argparse
import logging
from pathlib import Path

from pipeline.base import Pipeline
from pipeline.classify.step import build_classify_step
from pipeline.enrich import EnrichStep
from pipeline.etl import EtlStep
from pipeline.evaluate import run_evaluation


def main() -> None:
    parser = argparse.ArgumentParser(description="Process one delivery folder.")
    parser.add_argument("delivery", type=Path, nargs="?", help="e.g. raw-data/delivery_1")
    parser.add_argument("--evaluate", type=Path, metavar="LABELS_CSV",
                        help="evaluate the current labels, e.g. raw-data/labelled_sample.csv")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if args.evaluate:
        if not args.evaluate.is_file():
            parser.error(f"not a file: {args.evaluate}")
        run_evaluation(args.evaluate)
        return
    if args.delivery is None or not args.delivery.is_dir():
        parser.error(f"not a folder: {args.delivery}")

    steps = [EtlStep(), EnrichStep(), build_classify_step()]
    Pipeline(steps=steps).run(args.delivery)


if __name__ == "__main__":
    main()
