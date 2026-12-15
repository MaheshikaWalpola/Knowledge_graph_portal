#!/usr/bin/env python3
"""
Read-only export of the SHACL generation log from MongoDB.

Writes into --out (default ./exports):
  generations_<tag>_<date>.json / .csv   every matching row
  summary_<tag>_<date>.csv               per (model, run_index): rows, parse_ok, shacl_valid, errors
  problems_<tag>_<date>.csv              missing / duplicate (statement, model, run) cells, if any
  runs_<tag>_<date>.json                 the run log, with --runs-collection
  generations_<tag>_<date>.meta.json     script, run date, filter, row counts, sha256 of each file

Examples:
  python export_generations.py --list-collections
  python export_generations.py --tag R1 --expect 540 --runs-collection validation_runs
  python export_generations.py --tag none            # untagged rows made in the UI
  python export_generations.py --all --since 2026-11-19

Connection: MONGODB_URI and MONGODB_DB from .env (or --uri / --db).
"""
import argparse
import csv
import hashlib
import json
import os
import sys
from collections import Counter, defaultdict
from datetime import date, datetime, timezone
from pathlib import Path

from dotenv import load_dotenv
from pymongo import MongoClient

load_dotenv()

# CSV column order; fields not listed are appended alphabetically, so nothing is dropped.
CSV_COLUMNS = [
    "generation_id", "round_id", "experiment_tag", "statement_id", "statement_text",
    "rule_type", "intended_error_class", "model_id", "model_id_returned", "provider",
    "host", "temperature", "seed", "prompt_version", "prompt_override", "run_index",
    "calls", "stage", "repair_of", "parse_ok", "shacl_valid", "error",
    "targets_count", "validation_result", "duration_ms", "created_at",
    "schema_id", "user_email", "shape_ttl", "_id",
]


def to_plain(docs):
    """Mongo documents -> plain JSON values (ObjectId -> str, datetime -> ISO 8601)."""
    convert = lambda v: v.isoformat() if isinstance(v, datetime) else str(v)
    return json.loads(json.dumps(docs, default=convert))


def write_json(path, rows):
    path.write_text(json.dumps(rows, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def write_csv(path, rows, columns=None):
    def cell(v):
        if v is None:
            return ""
        if isinstance(v, bool):
            return "true" if v else "false"
        if isinstance(v, (dict, list)):
            return json.dumps(v, ensure_ascii=False, sort_keys=True)
        return v

    columns = columns or list(rows[0])
    with path.open("w", encoding="utf-8-sig", newline="") as fh:  # utf-8-sig: Excel-friendly
        writer = csv.writer(fh)
        writer.writerow(columns)
        writer.writerows([cell(r.get(c)) for c in columns] for r in rows)


def in_window(day, since, until):
    """day is the first 10 characters (YYYY-MM-DD) of an ISO timestamp."""
    return not (since and day < since) and not (until and day > until)


def statement_of(row):
    return row.get("statement_id") or row.get("statement_text")


def build_filter(args):
    query = {}
    if not args.all:
        query["experiment_tag"] = None if args.tag.lower() in ("none", "null") else args.tag
    if args.model:  # match the requested id or the id the API returned
        query["$or"] = [{"model_id": {"$in": args.model}}, {"model_id_returned": {"$in": args.model}}]
    if args.stage != "all":
        query["stage"] = args.stage
    if args.statement_id:
        query["statement_id"] = {"$in": args.statement_id}
    if args.run_index:
        query["run_index"] = {"$in": args.run_index}
    if args.user:
        query["user_email"] = args.user
    if args.prompt_version:
        query["prompt_version"] = args.prompt_version
    return query


def summarise(raw):
    """One line per (model_id, run_index), plus a TOTAL line."""
    def line(model, run, items):
        n = len(items)
        parsed = sum(r.get("parse_ok") is True for r in items)
        valid = sum(r.get("shacl_valid") is True for r in items)
        times = [r["duration_ms"] for r in items if isinstance(r.get("duration_ms"), (int, float))]
        return {
            "model_id": model,
            "model_id_returned": " | ".join(sorted({str(r.get("model_id_returned")) for r in items})),
            "provider": " | ".join(sorted({str(r.get("provider")) for r in items})),
            "run_index": run,
            "rows": n,
            "statements": len({statement_of(r) for r in items}),
            "parse_ok": parsed,
            "shacl_valid": valid,
            "errors": sum(bool(r.get("error")) for r in items),
            "parse_ok_rate": round(parsed / n, 4),
            "shacl_valid_rate_of_parsed": round(valid / parsed, 4) if parsed else "",  # Spec-VR, Step 29
            "mean_duration_ms": round(sum(times) / len(times)) if times else "",
        }

    groups = defaultdict(list)
    for r in raw:
        groups[(str(r.get("model_id")), r.get("run_index"))].append(r)
    lines = [line(m, run, items) for (m, run), items in sorted(groups.items(), key=lambda g: (g[0][0], str(g[0][1])))]
    return lines + ([line("TOTAL", "", raw)] if raw else [])


def find_problems(raw):
    """Missing and duplicate (statement, model, run_index) cells. Rows are only reported, never changed."""
    ids = defaultdict(list)
    for r in raw:
        ids[(statement_of(r), r.get("model_id"), r.get("run_index"))].append(str(r.get("generation_id")))
    statements, models, runs = (sorted({key[i] for key in ids}, key=str) for i in range(3))
    # UI rows have no statement_id: each model got its own questions, so "missing" would be a false alarm.
    has_grid = any(r.get("statement_id") for r in raw)

    problems = []
    for s in statements:
        for m in models:
            for run in runs:
                found = ids.get((s, m, run), [])
                if len(found) > 1 or (not found and has_grid):
                    problems.append({"problem": "duplicate" if found else "missing", "statement": s, "model_id": m,
                                     "run_index": run, "rows": len(found), "generation_ids": " | ".join(found)})
    for r in raw:
        if not r.get("model_id_returned"):
            problems.append({"problem": "no_model_id_returned", "statement": statement_of(r),
                             "model_id": r.get("model_id"), "run_index": r.get("run_index"), "rows": 1,
                             "generation_ids": str(r.get("generation_id"))})
    return problems, len(statements) * len(models) * len(runs)


def parse_args():
    p = argparse.ArgumentParser(description="Read-only export of the SHACL generation log from MongoDB.")
    p.add_argument("--uri", default=os.getenv("MONGODB_URI") or os.getenv("MONGO_URI"), help="connection string (default: from .env)")
    p.add_argument("--db", default=os.getenv("MONGODB_DB") or os.getenv("MONGO_DB"), help="database name (default: from .env)")
    p.add_argument("--collection", default=os.getenv("GENERATIONS_COLLECTION", "shacl_generations"))
    p.add_argument("--runs-collection", default=os.getenv("RUNS_COLLECTION"), help="also export the run log")
    p.add_argument("--list-collections", action="store_true", help="print the collections and stop")
    # filters
    p.add_argument("--tag", help="experiment_tag: R1, R2, D ... or 'none' for untagged rows")
    p.add_argument("--all", action="store_true", help="export every tag")
    p.add_argument("--model", nargs="+", help="model ids (requested or returned)")
    p.add_argument("--stage", choices=["raw", "repaired", "all"], default="all")
    p.add_argument("--statement-id", nargs="+")
    p.add_argument("--run-index", nargs="+", type=int)
    p.add_argument("--user", help="user_email that produced the rows")
    p.add_argument("--prompt-version")
    p.add_argument("--since", help="created on or after this day, YYYY-MM-DD")
    p.add_argument("--until", help="created on or before this day, YYYY-MM-DD")
    # output
    p.add_argument("--out", default="exports", help="output folder")
    p.add_argument("--date", default=date.today().isoformat(), help="date used in file names (default: today)")
    p.add_argument("--no-email", action="store_true", help="leave user_email out of the files")
    p.add_argument("--expect", type=int, help="expected number of RAW rows, e.g. 540 for R1; exit code 1 if different")
    p.add_argument("--force", action="store_true", help="overwrite existing files")
    return p.parse_args()


def main():
    args = parse_args()
    if not args.uri or not args.db:
        sys.exit("Put MONGODB_URI and MONGODB_DB in .env or pass --uri and --db.")
    client = MongoClient(args.uri, serverSelectionTimeoutMS=8000, tz_aware=True)
    try:
        client.admin.command("ping")
    except Exception as exc:
        sys.exit(f"Cannot reach MongoDB: {exc}")
    db = client[args.db]
    collections = db.list_collection_names()

    if args.list_collections:
        for name in sorted(collections):
            print(f"{db[name].estimated_document_count():>8}  {name}")
        return 0
    if not args.all and not args.tag:
        sys.exit("Say what to export: --tag R1 (or R2, D, none) or --all.")
    for name in filter(None, [args.collection, args.runs_collection]):
        if name not in collections:
            sys.exit(f"Collection '{name}' is not in database '{args.db}'. Try --list-collections.")

    # ---- fetch (sorted, so two exports of the same data are identical)
    query = build_filter(args)
    rows = [r for r in to_plain(list(db[args.collection].find(query)))
            if in_window(str(r.get("created_at") or "")[:10], args.since, args.until)]
    rows.sort(key=lambda r: (str(r.get("generation_id")), r["_id"]))
    if not rows:
        print(f"No rows match {query} in {args.db}.{args.collection}. Nothing written.")
        return 1

    runs = None
    if args.runs_collection:
        # runs of the exported rounds, plus steps without a round_id (question generation) by the same users
        rounds = sorted({r["round_id"] for r in rows if r.get("round_id")})
        users = sorted({r["user_email"] for r in rows if r.get("user_email")})
        run_query = {"$or": [{"round_id": {"$in": rounds}}, {"round_id": None, "user_email": {"$in": users}}]}
        runs = [r for r in to_plain(list(db[args.runs_collection].find(run_query)))
                if in_window(str(r.get("started_at") or "")[:10], args.since, args.until)]
        runs.sort(key=lambda r: (str(r.get("started_at")), str(r.get("run_id"))))

    if args.no_email:
        for r in rows + (runs or []):
            r.pop("user_email", None)

    raw = [r for r in rows if r.get("stage", "raw") == "raw"]
    summary = summarise(raw)
    problems, expected = find_problems(raw)

    # ---- write
    label = "all" if args.all else "untagged" if args.tag.lower() in ("none", "null") else args.tag
    if args.model and len(args.model) == 1:
        label += "_" + args.model[0]
    label = "".join(ch if ch.isalnum() or ch in "._-" else "-" for ch in label)  # safe for file names
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    path = lambda what, ext: out / f"{what}_{label}_{args.date}.{ext}"

    seen = {key for r in rows for key in r}
    columns = [c for c in CSV_COLUMNS if c in seen] + sorted(seen - set(CSV_COLUMNS))
    jobs = [(path("generations", "json"), lambda p: write_json(p, rows)),
            (path("generations", "csv"), lambda p: write_csv(p, rows, columns)),
            (path("summary", "csv"), lambda p: write_csv(p, summary))]
    if problems:
        jobs.append((path("problems", "csv"), lambda p: write_csv(p, problems)))
    if runs is not None:
        jobs.append((path("runs", "json"), lambda p: write_json(p, runs)))
    meta_path = path("generations", "meta.json")

    existing = [str(p) for p in [p for p, _ in jobs] + [meta_path] if p.exists()]
    if existing and not args.force:
        sys.exit("Already exist (use --force, or another --date / --out):\n  " + "\n  ".join(existing))
    path("problems", "csv").unlink(missing_ok=True)  # no stale problems file after a clean re-run
    for p, write in jobs:
        write(p)

    meta = {
        "script": Path(__file__).name,
        "run_date": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "database": args.db,
        "collection": args.collection,
        "runs_collection": args.runs_collection,
        "filter": query,
        "since": args.since,
        "until": args.until,
        "rows_total": len(rows),
        "rows_raw": len(raw),
        "rows_repaired": len(rows) - len(raw),
        "rows_runs": None if runs is None else len(runs),
        "expected_raw_rows": expected,
        "problems": dict(Counter(p["problem"] for p in problems)),
        "expect": args.expect,
        "files": {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p, _ in jobs},
    }
    meta_path.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")

    # ---- report
    print(f"{args.db}.{args.collection}  filter {query}")
    print(f"rows: {len(rows)} total, {len(raw)} raw, {len(rows) - len(raw)} repaired\n")
    print(f"{'model_id':<34}{'run':>4}{'rows':>6}{'parse_ok':>10}{'valid':>7}{'errors':>8}")
    for s in summary:
        run = "-" if s["run_index"] is None else s["run_index"]
        print(f"{s['model_id'][:33]:<34}{run:>4}{s['rows']:>6}{s['parse_ok']:>10}{s['shacl_valid']:>7}{s['errors']:>8}")
    print("\nPROBLEMS: " + ", ".join(f"{n} {k}" for k, n in meta["problems"].items()) if problems
          else "\nNo missing or duplicate (statement, model, run) cells.")
    print("written:", *[p for p, _ in jobs], meta_path, sep="\n  ")

    if args.expect is not None and len(raw) != args.expect:
        print(f"\nFAILED: expected {args.expect} raw rows, found {len(raw)}.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())