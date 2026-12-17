#!/usr/bin/env python3
"""
For every shape of the study: which properties in its paths and queries never occur in the graph?
A shape can reach nodes and still never fire when it follows such a property.

  python NL2SHACL_script/check_used_properties.py --table <shape_table.csv> --planted <planted_results.csv> --out <folder>

Reads MongoDB and GraphDB, writes nothing there. Output: unused_properties.csv, one row per raw shape.
"""
import argparse
import csv
import re
import sys
from collections import Counter
from pathlib import Path

from check_expected_results import find_graphs, select
from paper_tables import read
from questions import SCHEMA
from run_shapes_on_graph import PREFIXES_KNOWN, load_rows

SPACES = {p: PREFIXES_KNOWN[p] for p in ("cmpo", "sosa")}


def properties(ttl):
    """Properties of the ontology and of SOSA that the shape names, without those in labels and messages."""
    logic = re.sub(r'(?<!")"(?!")[^"\n]*"', "", ttl)
    iris = {n + name for n in SPACES.values() for name in re.findall(f"<{re.escape(n)}(\\w+)>", logic)}
    iris |= {SPACES[p] + name for p, name in re.findall(r"\b(cmpo|sosa):(\w+)", logic)}
    return {i for i in iris if re.split("[#/]", i)[-1][0].islower()}


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--table", required=True)
    p.add_argument("--planted", required=True)
    p.add_argument("--out", required=True)
    args = p.parse_args()
    target = Path(args.out) / "unused_properties.csv"
    if target.exists():
        sys.exit(f"{target} exists already; choose another folder")
    graph = find_graphs(SCHEMA)[0]
    in_graph = {b["p"]["value"] for b in select(f"SELECT DISTINCT ?p WHERE {{ GRAPH <{graph}> {{ ?s ?p ?o }} }}")}
    shapes = {str(r["generation_id"]): r["shape_ttl"] or "" for rs in load_rows()[0] for r in rs}
    planted = read(args.planted)
    works, runs = {r["generation_id"]: r["outcome"] for r in planted}, {r["round_id"] for r in planted}
    rows = []
    for r in read(args.table):
        if r["round_id"] in runs and r["stage"] == "raw":
            unused = sorted(re.split("[#/]", i)[-1] for i in properties(shapes[r["generation_id"]]) - in_graph)
            rows.append({"question_number": r["question_number"], "model_requested": r["model_requested"], "unused_properties": " ".join(unused),
                         "outcome_on_graph": r["compared_with_expected"], "outcome_on_planted_violation": works.get(r["generation_id"], ""),
                         "generation_id": r["generation_id"]})
    with open(target, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, rows[0])
        w.writeheader()
        w.writerows(rows)
    count = Counter((bool(r["unused_properties"]), r["outcome_on_planted_violation"]) for r in rows
                    if int(r["question_number"]) <= 13 and r["outcome_on_graph"] == "agrees")
    print("Questions 1-13, shapes that agree on the graph:")
    for (unused, outcome), n in sorted(count.items()):
        print(f"  {'uses a property that is not in the graph' if unused else 'all properties are in the graph'}, {outcome} on the planted violation: {n}")


if __name__ == "__main__":
    main()
