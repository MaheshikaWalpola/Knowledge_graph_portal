#!/usr/bin/env python3
"""
Mutation test for the generated shapes of questions 1-13. run_shapes_on_planted.py tests one hand-made fault per question;
this script makes many faults by rule, so that nobody chooses them.

Start: the planted graphs with their fault taken out (the "healthy" value in the comment of each file). Each mutant changes one triple:
  other value   the object is replaced by another object of the same kind that the graph uses, or a text by a new one
  limit         a result value is replaced by a number from the question, or by that number plus or minus 0.1
  datatype      the result keeps its value and gets another datatype (question 3 only, the only one about datatypes)
  count         a triple is left out or a second value is added (question 1 only, the only one about a number of values)
The reference query of the question says whether a mutant is faulty or harmless. For question 4 the order is compared directly, and
mutants where the order is wrong only across steps are left out. At most --limit faulty and harmless mutants per question are drawn
(fixed seed), with equal numbers per kind of change as far as possible.

A shape finds a faulty mutant if it flags a node that is part of the fault and no other node, the same rule as for the planted violations.
The nodes of a fault are those of the reference query and, where several nodes are involved, their partners (see ACCEPTED).
A flagged node in a harmless mutant is a false alarm.
Local pySHACL only: no model call; MongoDB and GraphDB are only read.

Writes into --out (new folder): mutants.csv (one row per mutant), mutant_results.csv (one row per shape),
mutant_nodes.csv (one row per shape and mutant: the nodes of the fault and the nodes that the shape flags)
"""
import argparse
import csv
import random
import re
import sys
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from rdflib import RDF, XSD, Dataset, Graph, Literal, Namespace, URIRef

from questions import PREFIXES, QUERIES, QUESTIONS
from run_shapes_on_graph import PREFIXES_KNOWN, load_rows, run_shape
from run_shapes_on_planted import load_ontology, study_shapes

CMPO, SOSA, G, S = Namespace(PREFIXES_KNOWN["cmpo"]), Namespace(PREFIXES_KNOWN["sosa"]), URIRef("urn:g"), URIRef("urn:s")
ORDER = ("SELECT ?n WHERE { ?n cmpo:rawTimestamp ?r ; sosa:resultTime ?t ; cmpo:duringStep ?s . "
         "?m cmpo:rawTimestamp ?r2 ; sosa:resultTime ?t2 ; cmpo:duringStep ?s2 . FILTER(?r < ?r2 && ?t > ?t2 %s) } LIMIT 1")
# Nodes that a shape may name for the same fault, next to the nodes of the reference query (4 and 10: both observations of a wrong pair)
ACCEPTED = {
    2: "SELECT ?p WHERE { ?n sosa:observedProperty ?p }",
    4: "SELECT ?n ?m ?s WHERE { ?n cmpo:rawTimestamp ?r ; sosa:resultTime ?t ; cmpo:duringStep ?s . "
       "?m cmpo:rawTimestamp ?r2 ; sosa:resultTime ?t2 ; cmpo:duringStep ?s . FILTER(?r < ?r2 && ?t > ?t2) }",
    5: "SELECT ?s WHERE { ?n cmpo:duringStep ?s }",
    8: "SELECT ?c WHERE { ?n cmpo:madeOnPlatform ?c . ?c a cmpo:Chamber }",
    10: "SELECT ?n ?m ?s WHERE { ?n sosa:observedProperty ?p ; cmpo:duringStep ?s ; cmpo:rawTimestamp ?r ; sosa:hasSimpleResult ?v . "
        "?m sosa:observedProperty ?p ; cmpo:duringStep ?s ; cmpo:rawTimestamp ?r2 ; sosa:hasSimpleResult ?v2 . FILTER(?r < ?r2 && ?v > ?v2 && STRENDS(STR(?p), 'Usage')) }",
}


def healthy(path):
    """The planted graph with its one fault taken out."""
    text = path.read_text(encoding="utf-8")
    g = Graph().parse(data=text, format="turtle")
    prop, node = re.search(r"# Planted fault: (\S+) of (\S+)", text).groups()
    value = re.search(r"#\s+healthy: (.+)", text).group(1).strip()
    head = "\n".join(line for line in text.splitlines() if line.startswith("@prefix"))
    (s, p, o), = Graph().parse(data=f"{head}\n{node} {prop} {value} .", format="turtle")
    g.remove((s, p, None))
    g.add((s, p, o))
    return g


def mutants(q, g):
    """(kind, old triple or None, new triple or None) for every single change the rules allow."""
    classes = set(g.objects(None, RDF.type))
    pool = defaultdict(set)
    for s, p, o in g:
        if p != RDF.type:
            pool[p].add(o)
    limits = sorted({round(float(n) + d, 1) for n in re.findall(r"-?\d+(?:\.\d+)?", QUESTIONS[q - 1].replace("−", "-")) for d in (-.1, 0, .1)})
    out = []
    for s, p, o in sorted(g):
        if p == RDF.type:
            continue
        kind = set(g.objects(o, RDF.type))
        others = {x for x in pool[p] if x != o and set(g.objects(x, RDF.type)) == kind}
        if p == SOSA.observedProperty:
            others |= classes
        if isinstance(o, Literal) and o.datatype in (None, XSD.string):
            others.add(Literal(f"{o}x", datatype=o.datatype))
        out += [("other value", (s, p, o), (s, p, x)) for x in sorted(others)]
        if p == SOSA.hasSimpleResult:
            out += [("limit", (s, p, o), (s, p, Literal(str(n), datatype=XSD.float))) for n in limits if n != float(o)]
            if q == 3:
                out += [("datatype", (s, p, o), (s, p, Literal(v, datatype=d))) for d, v in
                        ((XSD.string, str(o)), (XSD.decimal, str(o)), (XSD.double, str(o)), (XSD.integer, str(int(float(o)))))]
        if q == 1:
            out += [("count", (s, p, o), None)] + [("count", None, (s, p, x)) for x in sorted(others)]
    return out


def changed(g, old, new):
    g = Graph() + g
    if old:
        g.remove(old)
    if new:
        g.add(new)
    return g


def reference(q, g, onto):
    d = Dataset()
    for name, part in ((G, g), (S, onto)):
        for t in part:
            d.graph(name).add(t)
    return {r[0] for r in d.query(PREFIXES + QUERIES[q].replace("{G}", str(G)).replace("{S}", str(S))) if r[0] is not None}


def faulty(q, g, onto):
    """True / False by the reference query; None if the question does not settle it."""
    if q == 4:
        same_step, anywhere = (bool(len(g.query(PREFIXES + ORDER % x))) for x in ("&& ?s = ?s2", ""))
        return None if anywhere and not same_step else same_step
    return bool(reference(q, g, onto))


def fault_nodes(q, g, onto):
    """The nodes that a shape may flag in a faulty mutant."""
    nodes = set() if q == 4 else reference(q, g, onto)
    if q in (4, 10):
        return nodes | {x for r in g.query(PREFIXES + ACCEPTED[q]) for x in r}
    if q in ACCEPTED:
        nodes |= {r[0] for n in set(nodes) for r in g.query(PREFIXES + ACCEPTED[q], initBindings={"n": n})}
    return nodes


def draw(rows, limit, rng):
    """Up to `limit` rows, taken in turn from each kind of change and property."""
    groups = defaultdict(list)
    for r in rows:
        groups[r[0], (r[1] or r[2])[1]].append(r)
    for v in groups.values():
        rng.shuffle(v)
    picked = []
    while len(picked) < limit and any(groups.values()):
        for k in sorted(groups):
            if groups[k] and len(picked) < limit:
                picked.append(groups[k].pop())
    return picked


def make(job):
    q, path, onto, limit = job
    rng, base = random.Random(q), healthy(path)
    assert not faulty(q, base, onto), f"question {q}: the healthy graph violates the question"
    found, want = {True: [], False: []}, 12 * limit
    everything = mutants(q, base)
    for m in draw(everything, want, rng):
        label = faulty(q, changed(base, *m[1:]), onto)
        if label is not None:
            found[label].append(m)
    rows = [(True, *m) for m in draw(found[True], limit, rng)] + [(False, *m) for m in draw(found[False], limit, rng)]
    return q, base, [(*r, fault_nodes(q, changed(base, *r[2:]), onto) if r[0] else set()) for r in rows], len(everything)


def test(job):
    """Runs one shape on the healthy graph and on every mutant of its question."""
    key, ttl, base, rows, onto, timeout = job
    res, flagged = run_shape(changed(base, None, None) + onto, ttl, timeout)
    if res["status"] != "evaluated":
        return key, None, res["reason"], []
    hits = []           # (flags something, flags a node of the fault and no other node, flagged nodes)
    for _, _, old, new, accepted in rows:
        r, f = run_shape(changed(base, old, new) + onto, ttl, timeout)
        hits.append(None if r["status"] != "evaluated" else (bool(f), bool(f) and f <= accepted, sorted(map(str, f))))
    return key, len(flagged), "", hits


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--planted", required=True)
    p.add_argument("--table", required=True, help="shape_table.csv")
    p.add_argument("--out", required=True)
    p.add_argument("--schema", default="CMPO_V2_682677")
    p.add_argument("--limit", type=int, default=30)
    p.add_argument("--timeout", type=float, default=600)
    p.add_argument("--workers", type=int, default=6)
    args = p.parse_args()
    out = Path(args.out)
    if out.exists():
        sys.exit(f"{out} exists already; choose a new folder")
    onto = load_ontology(args.schema)
    ttl = {str(r.get("generation_id")): r["shape_ttl"] for rs in load_rows()[0] for r in rs}
    shapes = study_shapes(args.table)
    with ProcessPoolExecutor(args.workers) as pool:
        data = {}
        for q, base, rows, total in pool.map(make, [(q, Path(args.planted) / f"q{q:02}.ttl", onto, args.limit) for q in range(1, 14)]):
            data[q] = base, rows
            print(f"Q{q}: {sum(r[0] for r in rows)} faulty and {sum(not r[0] for r in rows)} harmless mutants, {total} possible", flush=True)
        jobs = [(r["generation_id"], ttl[r["generation_id"]], *data[int(r["question_number"])], onto, args.timeout) for r in shapes]
        done = {}
        for key, on_healthy, reason, hits in pool.map(test, jobs):
            done[key] = on_healthy, reason, hits
            if len(done) % 20 == 0:
                print(f"{len(done)} of {len(jobs)} shapes", flush=True)
    out.mkdir(parents=True)

    def text(t):
        return " ".join(x.n3() for x in t) if t else ""

    with open(out / "mutants.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["mutant", "question_number", "label", "kind", "removed_triple", "added_triple", "nodes_of_the_fault"])
        for q, (_, rows) in data.items():
            for i, (bad, kind, old, new, accepted) in enumerate(rows, 1):
                w.writerow([f"q{q:02}_m{i:02}", q, "faulty" if bad else "harmless", kind, text(old), text(new), " ".join(sorted(str(n) for n in accepted))])
    results = []
    for r in shapes:
        q = int(r["question_number"])
        rows = data[q][1]
        on_healthy, reason, hits = done[r["generation_id"]]
        ran = on_healthy is not None
        found, alarm = [bool(h and h[1]) for h in hits], [bool(h and h[0]) for h in hits]
        results.append({"question_number": q, "model_requested": r["model_requested"], "stage": r["stage"], "outcome_on_real_graph": r["compared_with_expected"],
                        "runs": "yes" if ran else "no", "flagged_in_healthy_graph": on_healthy if ran else "",
                        "faulty_mutants": sum(x[0] for x in rows), "faulty_found": sum(f for x, f in zip(rows, found) if x[0]) if ran else "",
                        "harmless_mutants": sum(not x[0] for x in rows), "false_alarms": sum(a for x, a in zip(rows, alarm) if not x[0]) if ran else "",
                        "faulty_flagged_at_wrong_node": sum(a and not f for x, a, f in zip(rows, alarm, found) if x[0]) if ran else "",
                        "faulty_not_found": " ".join(f"m{i:02}" for i, (x, f) in enumerate(zip(rows, found), 1) if x[0] and not f) if ran else "",
                        "false_alarm_mutants": " ".join(f"m{i:02}" for i, (x, a) in enumerate(zip(rows, alarm), 1) if not x[0] and a) if ran else "",
                        "mutants_not_run": sum(h is None for h in hits) if ran else "", "not_evaluated_reason": reason,
                        "round_id": r["round_id"], "generation_id": r["generation_id"], "repair_of": r["repair_of"]})
    results.sort(key=lambda r: (r["stage"] != "raw", r["question_number"], r["model_requested"], r["round_id"]))
    with open(out / "mutant_results.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, results[0])
        w.writeheader()
        w.writerows(results)
    with open(out / "mutant_nodes.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["question_number", "model_requested", "stage", "mutant", "label", "nodes_of_the_fault", "flagged_nodes", "result", "generation_id"])
        for r in results:
            rows = data[r["question_number"]][1]
            for i, (x, h) in enumerate(zip(rows, done[r["generation_id"]][2]), 1):
                result = "not run" if h is None else ("found" if h[1] else "wrong node" if h[0] else "not found") if x[0] else "false alarm" if h[0] else "correct"
                w.writerow([r["question_number"], r["model_requested"], r["stage"], f"q{r['question_number']:02}_m{i:02}", "faulty" if x[0] else "harmless",
                            " ".join(sorted(str(n) for n in x[4])), " ".join(h[2]) if h else "", result, r["generation_id"]])
    print(dict(Counter((r["stage"], r["runs"]) for r in results)))


if __name__ == "__main__":
    main()
