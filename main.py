import argparse
import logging
from pathlib import Path

from pipeline.base import Pipeline
from pipeline.classify.step import build_classify_step
from pipeline.enrich import EnrichStep
from pipeline.extract import ExtractStep
from pipeline.load import LoadStep


def main() -> None:
    parser = argparse.ArgumentParser(description="Process one delivery folder.")
    parser.add_argument("delivery", type=Path, help="e.g. raw-data/delivery_1")
    args = parser.parse_args()

    if not args.delivery.is_dir():
        parser.error(f"not a folder: {args.delivery}")

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    steps = [ExtractStep(), LoadStep(), EnrichStep(), build_classify_step()]
    Pipeline(steps=steps).run(args.delivery)


if __name__ == "__main__":
    main()
