#!/usr/bin/env python3
"""
Item 4 of the paper data, part 1: run every logged shape of the twenty questions on the graph, one by one, and
record how many focus nodes it has and which nodes it flags. Local pySHACL only: no model call, nothing is
written to MongoDB or GraphDB.

It follows the portal's validation (backend/services/validation_service.py): ontology merged, subclass closure added,
pySHACL with inference="none", every sh:sparql on the node shape run once as a bulk query with a time limit.
Two differences: focus nodes are counted for every kind of target, and a node returned by a bulk query only
counts as flagged if it is a focus node of the shape (the portal counts it either way; see flagged_portal_way).

One JSON line per distinct shape goes to <out>/graph_runs.jsonl as soon as it is finished, so the script can be
stopped and started again. Node lists: <out>/flagged_nodes/<shape hash>.txt.gz
"""
import argparse
import gzip
import hashlib
import json
import os
import pickle
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))
from dotenv import load_dotenv  # noqa: E402
load_dotenv(ROOT / "backend" / ".env")
from pymongo import MongoClient  # noqa: E402
from pyshacl import validate  # noqa: E402
from rdflib import RDF, RDFS, BNode, Graph, Literal, Namespace, URIRef  # noqa: E402
from check_expected_results import find_graphs, select  # noqa: E402
from questions import QUESTIONS, SCHEMA  # noqa: E402
from services.shacl_verifier import shacl_structure_problem, unsupported_sparql_clauses  # noqa: E402
from services.shape_text import parse_shape  # noqa: E402
from services.validation_service import QueryTimeout, _query_deadline  # noqa: E402

SH = Namespace("http://www.w3.org/ns/shacl#")
# The portal adds missing @prefix lines from the ontology before it validates a shape; so does this script.
PREFIXES_KNOWN = {
    "cmpo": "https://vsr.informatik.tu-chemnitz.de/ontologies/cmpo#",
    "inst": "https://vsr.informatik.tu-chemnitz.de/ontologies/cmpo/instance/",
    "sosa": "http://www.w3.org/ns/sosa/", "sh": "http://www.w3.org/ns/shacl#",
    "rdf": str(RDF), "rdfs": str(RDFS), "xsd": "http://www.w3.org/2001/XMLSchema#", "owl": "http://www.w3.org/2002/07/owl#",
}
SLOW = {4, 10}      # ordering questions: their queries often reach the time limit, so they run last


def shape_hash(ttl):
    return hashlib.sha256((ttl or "").strip().encode("utf-8")).hexdigest()[:16]


def load_rows():
    """All logged shapes of the rounds that used exactly the twenty questions on the graph of the study. Read only."""
    db = MongoClient(os.environ["MONGODB_URI"])[os.environ["MONGODB_DB"]]
    rounds = {}
    for r in db.shacl_generations.find({"schema_id": SCHEMA}, {"user_email": 0}):
        rounds.setdefault(r["round_id"], []).append(r)
    keep = [rs for rs in rounds.values() if {r["statement_text"] for r in rs if r["stage"] == "raw"} == set(QUESTIONS)]
    runs = {}
    for v in db.validation_runs.find({}, {"user_email": 0}):
        runs.setdefault(v.get("round_id"), []).append(v)
    return sorted(keep, key=lambda rs: min(str(r["created_at"]) for r in rs)), runs


def load_graph(schema_id, cache):
    """The instance graph merged with the ontology, with the subclass closure, as the portal builds it."""
    if cache and Path(cache).exists():
        data = pickle.load(open(cache, "rb"))
    else:
        data = {}
        for key, name in zip(("instances", "schema"), find_graphs(schema_id)):
            data[key] = []
            for p in select(f"SELECT DISTINCT ?p WHERE {{ GRAPH <{name}> {{ ?s ?p ?o }} }}"):
                p = p["p"]["value"]
                for b in select(f"SELECT ?s ?o WHERE {{ GRAPH <{name}> {{ ?s <{p}> ?o }} }}"):
                    s, o = b["s"], b["o"]
                    data[key].append((s["type"], s["value"], p, o["type"], o["value"], o.get("datatype"), o.get("xml:lang")))
        if cache:
            pickle.dump(data, open(cache, "wb"))
    g, nodes = Graph(), {}

    def iri(kind, value):
        return nodes.setdefault((kind, value), BNode(value) if kind == "bnode" else URIRef(value))

    for key in ("instances", "schema"):
        while data[key]:
            st, s, p, ot, o, dt, lang = data[key].pop()
            obj = Literal(o, datatype=URIRef(dt) if dt else None, lang=lang) if "literal" in ot else iri(ot, o)
            g.add((iri(st, s), iri("uri", p), obj))
    total = len(g)
    for cls in set(g.subjects(RDFS.subClassOf, None)):
        for anc in list(g.transitive_objects(cls, RDFS.subClassOf)):
            if anc != cls:
                g.add((cls, RDFS.subClassOf, anc))
    return g, total


def focus_nodes(g, shapes):
    """Focus nodes of all targets in the shape file, and the kinds of target used."""
    nodes, kinds = set(), set()
    for c in shapes.objects(None, SH.targetClass):
        kinds.add("targetClass")
        for sub in set(g.transitive_subjects(RDFS.subClassOf, c)) | {c}:
            nodes.update(g.subjects(RDF.type, sub))
    for s in shapes.subjects(RDF.type, SH.NodeShape):
        if (s, RDF.type, RDFS.Class) in shapes:
            kinds.add("implicitClass")
            nodes.update(g.subjects(RDF.type, s))
    for p in shapes.objects(None, SH.targetSubjectsOf):
        kinds.add("targetSubjectsOf")
        nodes.update(g.subjects(p, None))
    for p in shapes.objects(None, SH.targetObjectsOf):
        kinds.add("targetObjectsOf")
        nodes.update(g.objects(None, p))
    for n in shapes.objects(None, SH.targetNode):
        kinds.add("targetNode")
        nodes.add(n)
    return nodes, sorted(kinds)


def run_shape(g, ttl, limit):
    shapes, used, error = parse_shape(ttl or "", PREFIXES_KNOWN)
    if shapes is None:
        return {"status": "not evaluated", "reason": "not valid Turtle: " + str(error)[:120].replace("\n", " ")}, set()
    if len(shapes) == 0:
        return {"status": "not evaluated", "reason": "no shape in the answer"}, set()
    focus, kinds = focus_nodes(g, shapes)
    res = {"focus_nodes": len(focus), "target_kinds": kinds, "prefixes_added": used != (ttl or "")}
    problem = shacl_structure_problem(shapes)
    selects = [(s, b, str(shapes.value(b, SH.select) or "")) for s, b in shapes.subject_objects(SH.sparql)
               if (s, SH.path, None) not in shapes]
    bad = sorted({c for _, _, q in selects for c in unsupported_sparql_clauses(q)})
    if problem or bad:
        return {**res, "status": "not evaluated", "reason": problem or "query uses " + " and ".join(bad)}, set()
    prefixes = {"rdf": RDF, "rdfs": RDFS, "xsd": "http://www.w3.org/2001/XMLSchema#", "owl": "http://www.w3.org/2002/07/owl#",
                "sh": SH, "sosa": "http://www.w3.org/ns/sosa/"}
    for d in shapes.objects(None, SH.declare):
        if shapes.value(d, SH.prefix) and shapes.value(d, SH.namespace):
            prefixes[str(shapes.value(d, SH.prefix))] = str(shapes.value(d, SH.namespace))
    header = "\n".join(f"PREFIX {k}: <{v}>" for k, v in prefixes.items()) + "\n"
    found = set()
    for _, _, q in selects:
        try:
            with _query_deadline(g, limit):
                found.update(row[0] for row in g.query(header + q) if row[0] is not None)
        except QueryTimeout:
            return {**res, "status": "not evaluated", "reason": f"query did not finish within {int(limit)} s"}, set()
        except Exception as e:
            return {**res, "status": "not evaluated", "reason": "query could not be run: " + str(e)[:120].replace("\n", " ")}, set()
    res["flagged_portal_way"] = len(found)
    flagged = found & focus
    for s, b, _ in selects:
        shapes.remove((s, SH.sparql, b))
        shapes.remove((b, None, None))
    try:
        _, report, _ = validate(g, shacl_graph=shapes, inference="none", advanced=False)
        if not isinstance(report, Graph):
            raise RuntimeError(str(report))
    except Exception as e:
        return {**res, "status": "not evaluated", "reason": "pySHACL error: " + str(e)[:120].replace("\n", " ")}, set()
    core = set(report.objects(None, SH.focusNode))
    res["flagged_portal_way"] = len(found | core)
    flagged |= core
    return {**res, "status": "evaluated", "reason": "", "flagged_nodes": len(flagged)}, flagged


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--out", required=True)
    p.add_argument("--schema", default=SCHEMA)
    p.add_argument("--graph-cache", help="file to keep a local copy of the graph in (do not commit it)")
    p.add_argument("--timeout", type=float, default=600, help="seconds per query; the portal uses 600")
    p.add_argument("--limit", type=int, help="stop after this many shapes (for a test)")
    args = p.parse_args()
    out = Path(args.out)
    (out / "flagged_nodes").mkdir(parents=True, exist_ok=True)
    log = out / "graph_runs.jsonl"
    done = {json.loads(line)["shape_hash"] for line in open(log, encoding="utf-8")} if log.exists() else set()

    rounds, _ = load_rows()
    todo = {}       # hash -> (priority, ttl); raw shapes of prompt p7 first, the slow questions last
    for rs in rounds:
        for r in rs:
            q = QUESTIONS.index(r["statement_text"]) + 1
            prio = (q in SLOW, r["stage"] != "raw", r["prompt_version"] != "p7")
            h = shape_hash(r["shape_ttl"])
            if h not in done and (h not in todo or prio < todo[h][0]):
                todo[h] = (prio, q, r["shape_ttl"])
    order = sorted(todo.items(), key=lambda kv: (kv[1][0], kv[1][1]))[:args.limit]
    print(f"{len(done)} shapes done, {len(order)} to do", flush=True)
    t = time.time()
    g, total = load_graph(args.schema, args.graph_cache)
    print(f"graph loaded: {total} triples, {len(g)} with the subclass closure ({time.time() - t:.0f}s)", flush=True)
    for i, (h, (_, q, ttl)) in enumerate(order, 1):
        t = time.time()
        res, flagged = run_shape(g, ttl, args.timeout)
        with gzip.open(out / "flagged_nodes" / f"{h}.txt.gz", "wt", encoding="utf-8") as f:
            f.write("\n".join(sorted(map(str, flagged))))
        with open(log, "a", encoding="utf-8") as f:
            f.write(json.dumps({"shape_hash": h, "question_number": q, "seconds": round(time.time() - t, 1), **res}) + "\n")
        print(f"{i}/{len(order)} Q{q} {res['status']} focus {res.get('focus_nodes')} flagged {res.get('flagged_nodes')} "
              f"{res['reason'][:70]} ({time.time() - t:.0f}s)", flush=True)
    print("FINISHED", flush=True)


if __name__ == "__main__":
    main()
