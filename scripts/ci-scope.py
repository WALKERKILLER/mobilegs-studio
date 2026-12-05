"""Select independent CI lanes. A main promotion always checks every component."""

import json
import os
import subprocess
from pathlib import Path

LANES = {"backend", "admin", "mobile"}


def lanes(paths, full=False):
    if full:
        return LANES
    result = set()
    for path in paths:
        if path == "Makefile":
            return LANES
        if path.startswith(
            (
                ".github/workflows/",
                ".github/rulesets/",
                "shared/",
                "scripts/ci-",
                "server/api.py",
            )
        ):
            return LANES
        if path.startswith(
            ("server/", "worker/", "tests/", "experiments/", "requirements")
        ):
            result.add("backend")
        if path.startswith("worker/viewer-tools"):
            result.add("mobile")
        if path.startswith("admin/"):
            result.add("admin")
        if path.startswith("mobile/"):
            result.add("mobile")
    return result


def promotion_allowed(pr, repository):
    if not pr or pr["base"]["ref"] != "main":
        return True
    return (
        pr["head"]["ref"] == "dev"
        and (pr["head"].get("repo") or {}).get("full_name") == repository
    )


if __name__ == "__main__":
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())
    pr = event.get("pull_request")
    if not promotion_allowed(pr, os.environ["GITHUB_REPOSITORY"]):
        raise SystemExit("main 仅接受本仓库 dev 的晋级 PR")
    full = (pr["base"]["ref"] if pr else os.environ["GITHUB_REF_NAME"]) == "main"
    base = pr["base"]["sha"] if pr else event.get("before")
    head = pr["head"]["sha"] if pr else os.environ["GITHUB_SHA"]
    files = []
    if base and base.strip("0") and not full:
        compare = [base + "..." + head] if pr else [base, head]
        raw = subprocess.check_output(
            ["git", "diff", "--name-only", "--no-renames", "-z", *compare, "--"]
        )
        files = raw.decode("utf-8", errors="surrogateescape").split("\0")
    else:
        full = True
    selected = lanes(files, full)
    with open(os.environ["GITHUB_OUTPUT"], "a") as out:
        for lane in sorted(LANES):
            print(f"{lane}={str(lane in selected).lower()}", file=out)
