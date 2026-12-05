"""Run identical training budgets for all selectors on one capture and fixed test views."""

import argparse
import json
import os
from pathlib import Path
from zipfile import ZipFile

from shared.protocol import IMAGE_TYPES
from worker.pipeline import reconstruct


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "capture",
        type=Path,
        help="train capture directory containing ordered photos or one MP4",
    )
    parser.add_argument("output", type=Path, help="new output directory")
    parser.add_argument(
        "--holdout",
        type=Path,
        help="independently captured, fixed test photos (Splatfacto)",
    )
    parser.add_argument(
        "--budgets",
        type=int,
        nargs="+",
        default=[40, 80, 120],
        choices=range(3, 121),
        metavar="N",
    )
    opts = parser.parse_args()
    inputs = sorted(
        p
        for p in opts.capture.iterdir()
        if p.is_file() and p.suffix.lower() in IMAGE_TYPES | {".mp4", ".mov", ".m4v"}
    )
    held = (
        sorted(p for p in opts.holdout.iterdir() if p.suffix.lower() in IMAGE_TYPES)
        if opts.holdout
        else []
    )
    if opts.holdout and (
        not held
        or opts.capture.resolve() == opts.holdout.resolve()
        or os.getenv("MGS_TRAINER") != "splatfacto"
    ):
        parser.error("use separate holdout photos with MGS_TRAINER=splatfacto")
    if not inputs:
        parser.error("empty capture")
    root = opts.output.resolve()
    root.mkdir(parents=True, exist_ok=False)
    archive = root / "capture.zip"
    with ZipFile(archive, "w") as z:
        for i, p in enumerate(inputs):
            z.write(p, f"{i:04}{p.suffix.lower()}")
    failed = False
    with (root / "results.jsonl").open("w") as report:
        for budget in opts.budgets:
            for method in ("uniform", "sharp", "novel", "diverse"):
                work = root / f"{budget}-{method}"
                work.mkdir()
                os.link(archive, work / "input.zip")
                stage = "selecting"

                def progress(value):
                    nonlocal stage
                    stage = value

                try:
                    reconstruct(work, progress, method, budget, held)
                    row = json.loads((work / "metrics.json").read_text())
                    row["status"] = "ready"
                except Exception:
                    row = {
                        "method": method,
                        "budget": budget,
                        "status": "failed",
                        "stage": stage,
                    }
                    failed = True
                report.write(json.dumps(row) + "\n")
                report.flush()
                print(method, budget, row["status"], flush=True)
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
