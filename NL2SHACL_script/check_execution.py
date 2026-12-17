#!/usr/bin/env python3
"""
Does running an embedded query once over the whole graph give the same result as standard SHACL-SPARQL, which runs it once per focus node?

  python NL2SHACL_script/check_execution.py --planted <folder> --table <shape_table.csv> --out <folder>

run_shapes_on_graph.py runs each query once and keeps the returned nodes that are focus nodes. Here every study shape with an embedded query
runs on each of the thirteen small graphs twice: that way, and by pySHACL alone with $this bound to each focus node. Both get the same
prefix declarations. The meaning of the question does not matter for this comparison, so every shape runs on every graph.
Local only: no model call; MongoDB and GraphDB are only read. Writes execution_check.csv, one row per shape and graph.
"""
import argparse
import csv
import sys
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from pyshacl import validate
from rdflib import RDF, RDFS, Graph, Literal

from paper_tables import read
from run_shapes_on_graph import PREFIXES_KNOWN, SH, focus_nodes, load_rows, parse_shape, run_shape
from run_shapes_on_planted import load_ontology


def with_prefixes(shapes):
    """The shapes graph with the prefix lines written into each query, the same ones that run_shape() uses."""
    prefixes = {"rdf": RDF, "rdfs": RDFS, "xsd": "http://www.w3.org/2001/XMLSchema#", "owl": "http://www.w3.org/2002/07/owl#", "sh": SH,
                "sosa": "http://www.w3.org/ns/sosa/"}
    for d in shapes.objects(None, SH.declare):
        prefixes[str(shapes.value(d, SH.prefix))] = str(shapes.value(d, SH.namespace))
    header = "\n".join(f"PREFIX {k}: <{v}>" for k, v in prefixes.items()) + "\n"
    for b, q in list(shapes.subject_objects(SH.select)):
        shapes.set((b, SH.select, Literal(header + str(q))))
    return shapes


def standard(g, ttl):
    """The flagged nodes by pySHACL alone."""
    shapes = with_prefixes(parse_shape(ttl, PREFIXES_KNOWN)[0])
    _, report, _ = validate(g, shacl_graph=shapes, inference="none", advanced=False)
    if not isinstance(report, Graph):
        raise RuntimeError(str(report))
    return set(report.objects(None, SH.focusNode))


def compare(job):
    ttl, graphs = job
    out = []
    for name, g in graphs:
        res, whole = run_shape(g, ttl, 600)
        if res["status"] != "evaluated":
            out.append((name, "not evaluated", "", "", res["reason"]))
            continue
        try:
            each = standard(g, ttl)
        except Exception as e:
            out.append((name, "standard execution fails", len(whole), "", str(e)[:150].replace("\n", " ")))
            continue
        out.append((name, "same" if whole == each else "different", len(whole), len(each), ""))
    return out


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--planted", required=True)
    p.add_argument("--table", required=True, help="shape_table.csv")
    p.add_argument("--out", required=True)
    p.add_argument("--schema", default="CMPO_V2_682677")
    p.add_argument("--workers", type=int, default=6)
    args = p.parse_args()
    target = Path(args.out) / "execution_check.csv"
    if target.exists():
        sys.exit(f"{target} exists already; choose another folder")
    runs = {r["round_id"] for r in read(Path(args.planted) / "planted_results.csv")}
    ttl = {str(r.get("generation_id")): r["shape_ttl"] or "" for rs in load_rows()[0] for r in rs}
    shapes = [r for r in read(args.table) if r["round_id"] in runs and r["stage"] == "raw" and "sh:select" in ttl[r["generation_id"]]]
    onto = load_ontology(args.schema)
    graphs = [(f"q{q:02}", Graph() + onto + Graph().parse(Path(args.planted) / f"q{q:02}.ttl", format="turtle")) for q in range(1, 14)]
    rows = []
    with ProcessPoolExecutor(args.workers) as pool:
        for r, res in zip(shapes, pool.map(compare, [(ttl[r["generation_id"]], graphs) for r in shapes])):
            rows += [{"question_number": r["question_number"], "model_requested": r["model_requested"], "graph": name, "result": result,
                      "flagged_whole_graph": a, "flagged_per_focus_node": b, "reason": why, "generation_id": r["generation_id"]} for name, result, a, b, why in res]
    with open(target, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, rows[0])
        w.writeheader()
        w.writerows(rows)
    print(len(shapes), "shapes with an embedded query;", dict(Counter(r["result"] for r in rows)))
    print("same, and at least one node flagged:", sum(r["result"] == "same" and r["flagged_whole_graph"] > 0 for r in rows))
    for (q, m, result, why), n in sorted(Counter((int(r["question_number"]), r["model_requested"], r["result"], r["reason"][:90]) for r in rows if r["result"] != "same").items()):
        print(f"  question {q}, {m}: {result} on {n} graphs {why}")


if __name__ == "__main__":
    main()
