#!/usr/bin/env python3
"""
Item 3 of the paper data: does the graph pass or fail each of the twenty questions, and which nodes violate it?
Runs the reference queries of questions.py on GraphDB (SELECT only, nothing is written to the database).

Writes into --out:
  expected_results.csv     one row per question: expected, found, violating nodes, nodes in scope, query
  violating_nodes.csv      question number, node (every violating node)

Run with the backend's Python:  python NL2SHACL_script/check_expected_results.py --out <new folder>
"""
import argparse
import csv
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))
from dotenv import load_dotenv  # noqa: E402
load_dotenv(ROOT / "backend" / ".env")
from SPARQLWrapper import JSON  # noqa: E402
from services.graphdb_service import _select_client  # noqa: E402
from questions import EXPECTED, PREFIXES, QUERIES, QUESTIONS, SCOPE  # noqa: E402


def select(query, limit_sec=120):
    """One SELECT. `timeout` ends the query on the server too, so a slow one does not keep GraphDB busy."""
    client = _select_client()
    client.setTimeout(limit_sec + 15)
    client.addParameter("timeout", str(limit_sec))
    client.setQuery(query)
    client.setReturnFormat(JSON)
    return client.query().convert()["results"]["bindings"]


def find_graphs(schema_id):
    rows = select("SELECT DISTINCT ?g WHERE { GRAPH ?g { ?s ?p ?o } FILTER(CONTAINS(STR(?g), '%s')) }" % schema_id)
    names = [r["g"]["value"] for r in rows]
    inst = [g for g in names if g.endswith(schema_id + "/instances")]
    onto = [g for g in names if g.endswith(schema_id)]
    if len(inst) != 1 or len(onto) != 1:
        sys.exit(f"expected one instance graph and one ontology graph for {schema_id}, found {len(inst)} and {len(onto)}")
    return inst[0], onto[0]


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--out", required=True)
    p.add_argument("--schema", default="CMPO_V2_682677")
    args = p.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    files = [out / "expected_results.csv", out / "violating_nodes.csv"]
    if any(f.exists() for f in files):
        sys.exit("result files exist already; choose a new folder")
    inst, onto = find_graphs(args.schema)
    results, nodes = [], []
    for q in range(1, 21):
        t = time.time()
        bad = sorted({r["n"]["value"] for r in select(PREFIXES + QUERIES[q].replace("{G}", inst).replace("{S}", onto)) if "n" in r})
        scope = int(select(PREFIXES + "SELECT (COUNT(DISTINCT ?n) AS ?c) WHERE { GRAPH <%s> { %s } }" % (inst, SCOPE[q]))[0]["c"]["value"])
        found = "fail" if bad else "pass"
        results.append([q, QUESTIONS[q - 1], EXPECTED[q], found, "yes" if found == EXPECTED[q] else "NO", len(bad), scope,
                        " | ".join(b.split("/")[-1] for b in bad[:3]), QUERIES[q].replace("{G}", "instance graph").replace("{S}", "ontology graph")])
        nodes += [[q, b] for b in bad]
        print(f"{q:2} expected {EXPECTED[q]} found {found} violating {len(bad)} of {scope} ({time.time() - t:.1f}s)", flush=True)
    for path, head, rows in ((files[0], ["question_number", "question", "expected", "found_on_graph", "as_expected", "violating_nodes",
                                         "nodes_in_scope", "examples", "reference_query"], results),
                             (files[1], ["question_number", "node"], nodes)):
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow(head)
            w.writerows(rows)


if __name__ == "__main__":
    main()
