"""Timed offline re-authoring trials. Run from a clean repository root."""

import argparse
import difflib
import hashlib
import json
import math
import subprocess
import sys
import time
from pathlib import Path

import yaml
from app.agent.analytics_sql import generate
from app.agent.semantics import CATALOG_PATH, load_contract

TRIALS = ("ast_to", "three_point_attempt_rate")


def digest(body):
    return hashlib.sha256(body.encode()).hexdigest()


def start(folder, key, author="rehearsal"):
    raw = CATALOG_PATH.read_text()
    spec = yaml.safe_load(raw)
    del spec["metrics"][key]
    folder.mkdir(mode=0o700)
    base = yaml.safe_dump(spec, sort_keys=False)
    (folder / "base.yml").write_text(base)
    (folder / "trial.yml").write_text(base)
    before = generate(load_contract(folder / "base.yml"))
    if any(key in content for content in before.values()):
        raise ValueError("Withheld key remains in a generated artifact")
    record = dict(
        author=author,
        key=key,
        catalog=digest(raw),
        base=digest(base),
        started=time.time(),
    )
    (folder / "start.json").write_text(json.dumps(record, allow_nan=False))
    return digest((folder / "start.json").read_text())


def verify(folder, record):
    base = folder / "base.yml"
    path = folder / "trial.yml"
    key = record["key"]
    if (
        key not in TRIALS
        or record["base"] != digest(base.read_text())
        or record["catalog"] != digest(CATALOG_PATH.read_text())
    ):
        raise ValueError("Trial input changed")
    before, after = load_contract(base), load_contract(path)
    expected = yaml.safe_load(CATALOG_PATH.read_text())
    if key in before.metrics or yaml.safe_load(path.read_text()) != expected:
        raise ValueError("Definition does not match the frozen specification")
    files = generate(after)
    if files != generate(load_contract(path)) or any(
        Path(k).read_text() != v for k, v in files.items()
    ):
        raise ValueError("Unstable or stale generated artifacts")
    old = generate(before)
    old["semantic_contract.yml"] = base.read_text()
    files["semantic_contract.yml"] = path.read_text()
    patch = "".join(
        "".join(
            difflib.unified_diff(
                old[k].splitlines(True), v.splitlines(True), "before/" + k, "after/" + k
            )
        )
        for k, v in files.items()
    )
    (folder / "trial.diff").write_text(patch)
    return digest(patch)


def finish(folder, pin=None):
    raw = (folder / "start.json").read_text()
    record = json.loads(raw)
    if (pin or record["author"] != "rehearsal") and pin != digest(raw):
        raise ValueError("Unrecognized trial start")
    receipt = folder / "receipt.json"
    if receipt.exists():
        raise ValueError("Trial already completed")
    outcome = {"passed": False, "trial": digest((folder / "trial.yml").read_text())}
    try:
        outcome["patch"] = verify(folder, record)
        subprocess.run(
            [
                sys.executable,
                "-m",
                "pytest",
                "-q",
                "-p",
                "no:cacheprovider",
                f"tests/test_metric_trial.py::test_transport[{record['key']}]",
                f"tests/test_metric_trial.py::test_consumers[{record['key']}]",
            ],
            check=True,
        )
        outcome["passed"] = True
    finally:
        seconds = time.time() - record["started"]
        outcome.update(seconds=seconds, within_budget=0 < seconds <= 14400)
        with (folder / "attempts.jsonl").open("a") as log:
            print(json.dumps(outcome), file=log)
    if not outcome["within_budget"]:
        raise ValueError("Four-hour trial limit exceeded")
    result = dict(
        start=digest(raw),
        attempts=digest((folder / "attempts.jsonl").read_text()),
        minutes=math.ceil(seconds / 60),
        key=record["key"],
        author=record["author"],
        patch=outcome["patch"],
        trial=outcome["trial"],
    )
    with receipt.open("x") as stream:
        print(json.dumps(result, sort_keys=True), file=stream)
    return digest(receipt.read_text())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--start", choices=TRIALS)
    parser.add_argument("--author", default="rehearsal")
    parser.add_argument("--start-sha256")
    args = parser.parse_args()
    if args.start:
        print(start(args.folder, args.start, args.author))
    else:
        print(finish(args.folder, args.start_sha256))
