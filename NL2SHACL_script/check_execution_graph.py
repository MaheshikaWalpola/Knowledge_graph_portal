#!/usr/bin/env python3
"""
The comparison of check_execution.py on the real graph, for a sample of focus nodes.

  python NL2SHACL_script/check_execution_graph.py --table <folder of shape_table.csv> --graph-cache <file> --out <folder>

For every study shape with an embedded query, up to --sample flagged and --sample other focus nodes are drawn (fixed seed). pySHACL alone,
with $this bound to each of these nodes, must flag exactly those that the shape flagged in the study (flagged_nodes/).
The shapes that were stopped by the time limit have no such list; for them the script only reports how many nodes of the sample are flagged,
next to the number that the reference query returns.
Local only: no model call; MongoDB and GraphDB are only read. Writes execution_check_graph.csv, one row per shape. Can be stopped and started again.
"""
import argparse
import csv
import gzip
import random
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

from pyshacl import validate
from rdflib import Graph, URIRef

from check_execution import with_prefixes
from paper_tables import read
from run_shapes_on_graph import PREFIXES_KNOWN, SH, focus_nodes, load_graph, load_rows, parse_shape

FIELDS = ["question_number", "model_requested", "outcome_on_real_graph", "result", "nodes_checked", "flagged_in_study", "flagged_per_focus_node",
          "expected", "focus_nodes", "seconds", "reason", "generation_id"]


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--table", required=True, help="folder with shape_table.csv, violating_nodes.csv, execution_check.csv and flagged_nodes/")
    p.add_argument("--out", required=True)
    p.add_argument("--graph-cache", help="local copy of the graph, see run_shapes_on_graph.py")
    p.add_argument("--schema", default="CMPO_V2_682677")
    p.add_argument("--sample", type=int, default=100)
    p.add_argument("--only", help="question numbers, for a test")
    args = p.parse_args()
    table, target = Path(args.table), Path(args.out) / "execution_check_graph.csv"
    done = {r["generation_id"] for r in read(target)} if target.exists() else set()
    ids = {r["generation_id"] for r in read(table / "execution_check.csv")}
    shapes = [r for r in read(table / "shape_table.csv") if r["generation_id"] in ids - done
              and (not args.only or r["question_number"] in args.only.split(","))]
    ttl = {str(r.get("generation_id")): r["shape_ttl"] or "" for rs in load_rows()[0] for r in rs}
    expected = defaultdict(set)
    for r in read(table / "violating_nodes.csv"):
        expected[r["question_number"]].add(r["node"])
    g, _ = load_graph(args.schema, args.graph_cache)
    print(len(shapes), "shapes to do; graph loaded", flush=True)
    new = not target.exists()
    with open(target, "a", newline="", encoding="utf-8-sig" if new else "utf-8") as f:
        w = csv.DictWriter(f, FIELDS)
        if new:
            w.writeheader()
        for i, r in enumerate(shapes, 1):
            q, gid = r["question_number"], r["generation_id"]
            row = {"question_number": q, "model_requested": r["model_requested"], "outcome_on_real_graph": r["compared_with_expected"], "generation_id": gid}
            stopped = "did not finish" in r["not_evaluated_reason"]
            if r["compared_with_expected"] == "not evaluated" and not stopped:
                row |= {"result": "cannot be run", "reason": r["not_evaluated_reason"][:150]}
            else:
                graph, _, _ = parse_shape(ttl[gid], PREFIXES_KNOWN)
                focus = {str(n) for n in focus_nodes(g, graph)[0]}
                flagged = set()
                if r["flagged_ids_file"]:
                    flagged = set(gzip.open(table / "flagged_nodes" / Path(r["flagged_ids_file"]).name, "rt", encoding="utf-8").read().split("\n")) - {""}
                rng = random.Random(int(q))
                nodes = []
                for group in (flagged & focus, focus - flagged):
                    nodes += rng.sample(sorted(group), min(args.sample, len(group)))
                row |= {"nodes_checked": len(nodes), "focus_nodes": len(focus), "expected": len(expected[q] & set(nodes)),
                        "flagged_in_study": "" if stopped else len(flagged & set(nodes))}
                t = time.time()
                if not nodes:
                    row |= {"result": "no focus node"}
                else:
                    try:
                        _, report, _ = validate(g, shacl_graph=with_prefixes(graph), inference="none", advanced=False, focus_nodes=[URIRef(n) for n in nodes])
                        if not isinstance(report, Graph):
                            raise RuntimeError(str(report))
                        found = {str(n) for n in report.objects(None, SH.focusNode)}
                        row |= {"flagged_per_focus_node": len(found),
                                "result": "stopped in the study" if stopped else "same" if found == flagged & set(nodes) else "different"}
                    except Exception as e:
                        row |= {"result": "standard execution fails", "reason": str(e)[:150].replace("\n", " ")}
                row["seconds"] = round(time.time() - t, 1)
            w.writerow(row)
            f.flush()
            print(f"{i}/{len(shapes)} Q{q} {r['model_requested'][:20]} {row['result']} checked {row.get('nodes_checked')} study {row.get('flagged_in_study')} "
                  f"standard {row.get('flagged_per_focus_node')} expected {row.get('expected')} ({row.get('seconds')} s)", flush=True)
    rows = read(target)
    print("FINISHED", dict(Counter(r["result"] for r in rows)))


if __name__ == "__main__":
    sys.exit(main())
