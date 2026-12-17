#!/usr/bin/env python3
"""
The one export script for the portal's MongoDB logs. It only reads MongoDB and never writes e-mail addresses.

Default: only runs on the graph of the study that used the same 20 questions AND completed generation, verification and validation.
A run with poor shapes is kept; only unfinished runs are left out.

  python NL2SHACL_script/export_mongodb.py --out <new folder>                        complete runs, all prompt versions
  python NL2SHACL_script/export_mongodb.py --out <new folder> --prompt-version p7    complete runs, prompt p7 only
  python NL2SHACL_script/export_mongodb.py --out <new folder> --all                  everything in the logs, no filter

Writes:
  runs.csv                 one row per run; "exported" says yes or no, "reason" says what is missing
  shapes.csv / .json       the generated and repaired shapes with all logged fields (collection shacl_generations)
  timing_log.csv / .json   start, end and duration of every step (collection validation_runs)
"""
import argparse
import csv
import json
import os
import sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv
from pymongo import MongoClient

from questions import QUESTIONS, SCHEMA

STEPS = {"shacl_generation": "generation", "shacl_verification": "verification", "validation": "validation"}
FIRST_COLUMNS = {
    "shapes": ["generation_id", "round_id", "statement_text", "model_id", "model_id_returned", "provider", "prompt_version",
               "stage", "repair_of", "parse_ok", "shacl_valid", "error", "duration_ms", "created_at"],
    "timing_log": ["round_id", "run_id", "step", "status", "model_id", "started_at", "finished_at", "duration_ms"],
}


def missing_parts(shapes, steps):
    """What a run lacks to count as complete; empty list = complete."""
    missing = []
    asked = Counter(s["statement_text"] for s in shapes if s["stage"] == "raw")
    if set(asked) != set(QUESTIONS):
        missing.append("other questions")
    elif asked != Counter(QUESTIONS):
        missing.append("more than one raw shape for a question")
    for step, name in STEPS.items():
        logged = [v for v in steps if v["step"] == step]
        done = [v for v in logged if v["status"] == "completed"]
        if not logged:
            missing.append(f"{name} not run")
        elif not done:
            missing.append(f"{name} {logged[-1]['status']}")
        elif step == "validation" and not any(v.get("detail") for v in done):
            missing.append("validation has no totals")
    return missing


def write(out, name, rows, formats=("csv", "json")):
    if "json" in formats:
        (out / f"{name}.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    fields = {k for r in rows for k in r}
    first = [c for c in FIRST_COLUMNS.get(name, list(rows[0])) if c in fields]
    with open(out / f"{name}.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, first + sorted(fields - set(first)))
        w.writeheader()
        w.writerows({k: json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v for k, v in r.items()} for r in rows)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--out", required=True, help="new folder; the script stops if it exists")
    p.add_argument("--prompt-version", help="for example p7")
    p.add_argument("--all", action="store_true", help="export every row, also unfinished runs and other questions")
    args = p.parse_args()
    if args.all and args.prompt_version:
        p.error("use --all or --prompt-version, not both")
    out = Path(args.out)
    if out.exists():
        sys.exit(f"{out} exists already; choose a new folder")

    load_dotenv(Path(__file__).resolve().parent.parent / "backend" / ".env")
    db = MongoClient(os.environ["MONGODB_URI"], serverSelectionTimeoutMS=8000)[os.environ["MONGODB_DB"]]

    def read(collection, time_field):
        rows = list(db[collection].find({}, {"user_email": 0}))
        rows = json.loads(json.dumps(rows, default=lambda v: v.isoformat() if isinstance(v, datetime) else str(v)))
        return sorted(rows, key=lambda r: (str(r.get(time_field)), r["_id"]))

    shapes, timing = read("shacl_generations", "created_at"), read("validation_runs", "started_at")
    by_run, steps = defaultdict(list), defaultdict(list)
    for s in shapes:
        by_run[s["round_id"]].append(s)
    for t in timing:
        steps[t.get("round_id")].append(t)

    runs, keep = [], set()
    for rid, rows in by_run.items():
        first, missing = rows[0], missing_parts(rows, steps[rid])
        raw = [r for r in rows if r["stage"] == "raw"]
        if not args.all and (first["schema_id"] != SCHEMA or "other questions" in missing or args.prompt_version not in (None, first["prompt_version"])):
            continue
        if args.all or not missing:
            keep.add(rid)
        runs.append({"model": first["model_id"], "prompt_version": first["prompt_version"], "date_utc": first["created_at"][:16],
                     "exported": "yes" if rid in keep else "no", "complete": "no" if missing else "yes", "reason": "; ".join(missing),
                     "raw_shapes": len(raw), "repaired_shapes": len(rows) - len(raw), "parse": sum(bool(r["parse_ok"]) for r in raw),
                     "valid_shacl": sum(bool(r["shacl_valid"]) for r in raw), "round_id": rid})
    if not keep:
        sys.exit("no run matches")
    if not args.all:
        shapes = [s for s in shapes if s["round_id"] in keep]
        timing = [t for t in timing if t.get("round_id") in keep]

    # safety check before anything is written: no account e-mail inside any other field
    text = json.dumps([shapes, timing], ensure_ascii=False)
    emails = {e for c in ("shacl_generations", "validation_runs") for e in db[c].distinct("user_email") if e}
    if any(e in text for e in emails):
        sys.exit("an e-mail address was found inside another field; nothing written")

    out.mkdir(parents=True)
    write(out, "runs", runs, ("csv",))
    write(out, "shapes", shapes)
    write(out, "timing_log", timing)
    print(f"{len(keep)} of {len(runs)} runs exported: {len(shapes)} shapes, {len(timing)} timing rows -> {out}")
    if not args.all:
        for (version, model), n in sorted(Counter((r["prompt_version"], r["model"]) for r in runs if r["exported"] == "yes").items()):
            print(f"  {version}  {model}: {n}")
        for r in runs:
            if r["exported"] == "no":
                print("  left out:", r["prompt_version"], r["model"], r["date_utc"], "-", r["reason"])


if __name__ == "__main__":
    main()
