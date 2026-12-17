#!/usr/bin/env python3
"""
Runs the generated shapes of questions 1-13 on small graphs with one planted violation each. The real graph satisfies
these questions, so there a working shape and a shape that does nothing give the same result; here they do not.

Uses the same validation code as run_shapes_on_graph.py. Local pySHACL only: no model call; MongoDB and GraphDB are only read.
Shapes: the first two complete runs per model with prompt p7 (raw, and the repaired version where there is one).

Reads   <planted>/q01.ttl ... q13.ttl and manifest.csv, <table> (shape_table.csv)
Writes  <planted>/planted_results.csv   one row per shape
  catches          yes if the shape flags the violating node (or an accepted alternative)
  correct_flagged  number of correct nodes that the shape flags
  outcome          works / misses / over-flags / misses and over-flags / vacuous / not evaluated
"""
import argparse
import csv
import sys
from collections import Counter, defaultdict
from pathlib import Path

from run_shapes_on_graph import RDFS, BNode, Graph, Literal, URIRef, find_graphs, load_rows, run_shape, select

FIELDS = ["question_number", "model_requested", "stage", "outcome", "catches", "correct_flagged", "context_flagged", "flagged_nodes",
          "focus_nodes", "not_evaluated_reason", "outcome_on_real_graph", "flagged_ids", "round_id", "generation_id", "repair_of"]


def load_ontology(schema_id, closure=True):
    """The ontology graph, with the subclass closure as the portal builds it."""
    g, name = Graph(), find_graphs(schema_id)[1]

    def term(b):
        if b["type"] == "bnode":
            return BNode(b["value"])
        if "literal" in b["type"]:
            return Literal(b["value"], datatype=URIRef(b["datatype"]) if "datatype" in b else None, lang=b.get("xml:lang"))
        return URIRef(b["value"])

    for b in select(f"SELECT ?s ?p ?o WHERE {{ GRAPH <{name}> {{ ?s ?p ?o }} }}"):
        g.add((term(b["s"]), term(b["p"]), term(b["o"])))
    for cls in set(g.subjects(RDFS.subClassOf, None)) if closure else ():
        for anc in list(g.transitive_objects(cls, RDFS.subClassOf)):
            if anc != cls:
                g.add((cls, RDFS.subClassOf, anc))
    return g


def study_shapes(table):
    """Rows of the first two complete p7 runs of each model, questions 1-13."""
    rows = [r for r in csv.DictReader(open(table, encoding="utf-8-sig")) if r["prompt_version"] == "p7" and r["run_complete"] == "yes"]
    start = defaultdict(dict)
    for r in rows:
        if r["stage"] == "raw":
            d = start[r["model_requested"]]
            d[r["round_id"]] = min(d.get(r["round_id"], "z"), r["created_at_utc"])
    keep = {k for d in start.values() for k in sorted(d, key=d.get)[:2]}
    return [r for r in rows if r["round_id"] in keep and int(r["question_number"]) <= 13]


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--planted", required=True)
    p.add_argument("--table", required=True, help="shape_table.csv")
    p.add_argument("--schema", default="CMPO_V2_682677")
    p.add_argument("--timeout", type=float, default=600)
    args = p.parse_args()
    folder = Path(args.planted)
    out = folder / "planted_results.csv"
    if out.exists():
        sys.exit(f"{out} exists already")
    roles = defaultdict(dict)
    for m in csv.DictReader(open(folder / "manifest.csv", encoding="utf-8-sig")):
        roles[int(m["question_number"])][m["node"]] = m["role"]
    onto = load_ontology(args.schema)
    print(len(onto), "ontology triples with the subclass closure")
    graphs = {}
    for q in range(1, 14):
        graphs[q] = Graph() + onto
        graphs[q].parse(folder / f"q{q:02}.ttl", format="turtle")
    ttl = {str(r.get("generation_id")): r["shape_ttl"] for rs in load_rows()[0] for r in rs}
    results = []
    for r in study_shapes(args.table):
        q = int(r["question_number"])
        res, flagged = run_shape(graphs[q], ttl[r["generation_id"]], args.timeout)
        ids = {str(n) for n in flagged}
        c = Counter(roles[q].get(i, "unknown").replace("_alternative", "") for i in ids)
        if res["status"] != "evaluated":
            outcome = "not evaluated"
        elif not res["focus_nodes"]:
            outcome = "vacuous"
        else:
            outcome = {(True, False): "works", (False, False): "misses", (True, True): "over-flags",
                       (False, True): "misses and over-flags"}[c["violating"] > 0, c["correct"] > 0]
        ran = res["status"] == "evaluated"
        results.append({"question_number": q, "model_requested": r["model_requested"], "stage": r["stage"], "outcome": outcome,
                        "catches": ("yes" if c["violating"] else "no") if ran else "", "correct_flagged": c["correct"] if ran else "",
                        "context_flagged": c["context"] + c["unknown"] if ran else "", "flagged_nodes": len(ids) if ran else "",
                        "focus_nodes": res.get("focus_nodes", ""), "not_evaluated_reason": res["reason"],
                        "outcome_on_real_graph": r["compared_with_expected"], "flagged_ids": " ".join(sorted(i.split("/")[-1] for i in ids)),
                        "round_id": r["round_id"], "generation_id": r["generation_id"], "repair_of": r["repair_of"]})
    results.sort(key=lambda r: (r["stage"] != "raw", r["question_number"], r["model_requested"], r["round_id"]))
    with open(out, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, FIELDS)
        w.writeheader()
        w.writerows(results)
    for stage in ("raw", "repaired"):
        print(stage, dict(Counter(r["outcome"] for r in results if r["stage"] == stage)))


if __name__ == "__main__":
    main()
