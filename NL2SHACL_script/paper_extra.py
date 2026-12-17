#!/usr/bin/env python3
"""
Further numbers of the paper. Needs only Python and rdflib, no database.

  python paper_extra.py --table <shape_table.csv> --planted <planted_results.csv> --mutants <folder> --shapes <folder> --out <folder>

1. node level   precision, recall, F1 and Jaccard index of the flagged nodes for the violated questions
2. causes       logic, reach and run time of the shapes that do not agree
3. agreement as a check without a reference: the same nodes as the other run of the model; as most shapes of the other models
4. one correct shape as the reference: how many other correct shapes have the same triples?
5. question 19  the weaker reading, tested on a small graph
6. mutants      results of run_mutants.py
7. execution    results of check_execution.py and check_execution_graph.py (two CSV files beside the shape table)

--shapes is the folder with one Turtle file per shape (make_anonymous_copy.py writes it); the rows are matched by its shape_table.csv.
Writes numbers_extra.txt and baselines.csv.
"""
import argparse
import csv
import gzip
import re
import sys
from collections import Counter, defaultdict
from itertools import permutations
from pathlib import Path

from rdflib import RDF, RDFS, BNode, Graph, Literal, Namespace, URIRef
from rdflib.compare import to_isomorphic

from paper_tables import read, share

SH = Namespace("http://www.w3.org/ns/shacl#")
HUMAN = {SH.message, SH.name, SH.description, SH.severity, SH.order, SH.group, RDFS.label, RDFS.comment, SH.declare, SH.prefixes}
WEAK = """@prefix cmpo: <%s> . @prefix sosa: <http://www.w3.org/ns/sosa/> . @prefix e: <http://example.org/test/> . @prefix xsd: <http://www.w3.org/2001/XMLSchema#> .
e:with a cmpo:PolishingStep . e:obs a cmpo:CMPObservation , sosa:Observation ; cmpo:duringStep e:with ; sosa:hasSimpleResult "89.9"^^xsd:float ;
  cmpo:rawTimestamp "482251000.667"^^xsd:decimal . e:without a cmpo:PolishingStep ."""


def structure(path):
    """The triples of a shape without texts for people, names of shapes and layout of the queries; None if it does not parse."""
    try:
        g = Graph().parse(path, format="turtle")
    except Exception:
        return None
    out, names = Graph(), {s: BNode() for s in g.subjects(RDF.type, SH.NodeShape) if isinstance(s, URIRef)}
    for s, p, o in g:
        if p in HUMAN or (p, o) in ((RDF.type, SH.SPARQLConstraint), (RDF.type, SH.PropertyShape)):
            continue
        if p == SH.select:
            o = Literal(re.sub(r"\s+", " ", str(o)).strip())
        out.add((names.get(s, s), p, names.get(o, o)))
    return to_isomorphic(out).graph_digest() if len(out) else None


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for a in ("--table", "--planted", "--mutants", "--shapes", "--out"):
        p.add_argument(a, required=True)
    args = p.parse_args()
    table, out, folder = Path(args.table), Path(args.out), Path(args.shapes)
    if any((out / n).exists() for n in ("numbers_extra.txt", "baselines.csv")):
        sys.exit("the results exist already; choose another folder")
    out.mkdir(parents=True, exist_ok=True)
    planted = read(args.planted)
    works = {r["generation_id"]: r["outcome"] for r in planted}
    runs = {r["round_id"] for r in planted}
    rows = [r for r in read(table) if r["round_id"] in runs]
    for r in rows:
        r["q"], r["planted"], r["outcome"] = int(r["question_number"]), works.get(r["generation_id"], ""), r["compared_with_expected"]
        if r["outcome"] in ("not evaluated", "vacuous"):
            r["nodes"] = None
        elif r["outcome"] == "agrees":
            r["nodes"] = "expected"
        else:
            path = r["flagged_ids_file"] and table.parent / "flagged_nodes" / Path(r["flagged_ids_file"]).name
            r["nodes"] = gzip.open(path, "rt", encoding="utf-8").read() if int(r["flagged_nodes"]) else "nothing"
    raw = [r for r in rows if r["stage"] == "raw"]
    questions = {int(r["question_number"]): r for r in read(table.parent / "expected_results.csv")}
    lines = []

    def ok(r):
        return r["outcome"] == "agrees"

    def right(r):
        return ok(r) and (r["q"] > 13 or r["planted"] == "works")

    # 1. node level. A shape without a result finds nothing: recall 0, precision not defined.
    scores = []
    for r in raw:
        if r["q"] > 13:
            e, f, hit = (int(r[k] or 0) for k in ("expected_violating_nodes", "flagged_nodes", "flagged_and_expected"))
            scores.append((r, hit / f if f else None, hit / e, 2 * hit / (e + f), hit / (e + f - hit)))
    mean = lambda v: sum(v) / len(v)
    defined = [x[1] for x in scores if x[1] is not None]
    lines += ["1. Node level, violated questions (14-20), mean over shapes",
              f"  precision {mean(defined):.2f} ({len(defined)} of {len(scores)} shapes flag a node), recall {mean([x[2] for x in scores]):.2f}, "
              f"F1 {mean([x[3] for x in scores]):.2f}, Jaccard {mean([x[4] for x in scores]):.2f}, exact agreement {mean([ok(x[0]) for x in scores]):.2f}"]
    for q in range(14, 21):
        mine = [x for x in scores if x[0]["q"] == q]
        prec = [x[1] for x in mine if x[1] is not None]
        lines.append(f"  question {q}: precision {mean(prec):.2f} (n={len(prec)}), recall {mean([x[2] for x in mine]):.2f}, F1 {mean([x[3] for x in mine]):.2f}, exact {mean([ok(x[0]) for x in mine]):.2f}")
    lines.append("  F1 of the shapes that do not agree: " + ", ".join(f"question {q}: {v:.4f} ({n})" for (q, v), n in sorted(Counter((x[0]["q"], round(x[3], 4)) for x in scores if not ok(x[0])).items())))
    lines.append(f"  shapes with F1 between 0.01 and 0.99 (exclusive): {sum(.01 < x[3] < .99 for x in scores)}")
    false = [int(r["flagged_nodes"]) - int(r["flagged_and_expected"]) for r in raw if r["outcome"] == "over-flags"]
    lines.append(f"  wrongly flagged nodes of the {len(false)} over-flagging shapes: {min(false)} to {max(false)}")

    # 2. causes
    slow = [r for r in raw if "did not finish" in r["not_evaluated_reason"]]
    lines += ["2. Shapes that do not agree", f"  {sum(not ok(r) for r in raw)}: wrong nodes {sum(r['outcome'] in ('misses', 'over-flags') for r in raw)}, "
              f"no node reached {sum(r['outcome'] == 'vacuous' for r in raw)}, stopped by the time limit {len(slow)} (right on the small graph: {sum(r['planted'] == 'works' for r in slow)}), "
              f"cannot be run {sum(r['outcome'] == 'not evaluated' for r in raw) - len(slow)}",
              f"  agree, among the shapes that give a result: {share(raw, ok, lambda r: r['outcome'] != 'not evaluated')}",
              f"  upper estimate (agrees, or stopped by the time limit and works on the small graph): {share(raw, lambda r: ok(r) or (r in slow and r['planted'] == 'works'))}",
              f"  without the four questions about synthetic observations only (12, 13, 15, 16): {share([r for r in raw if r['q'] not in (12, 13, 15, 16)], ok)}"]

    # 3. agreement between shapes as a check
    by = defaultdict(list)
    for r in raw:
        by[r["q"]].append(r)
    for r in raw:
        other_run = next(x for x in by[r["q"]] if x["model_requested"] == r["model_requested"] and x is not r)
        r["self"] = r["nodes"] is not None and r["nodes"] == other_run["nodes"]
        votes = Counter(x["nodes"] for x in by[r["q"]] if x["model_requested"] != r["model_requested"] and x["nodes"] is not None).most_common(2)
        winner = votes[0][0] if votes and (len(votes) == 1 or votes[0][1] > votes[1][1]) else None
        r["majority"] = r["nodes"] is not None and r["nodes"] == winner
    base = []
    for name, key in (("Same nodes as the other run of the model", "self"), ("Same nodes as most shapes of the other models", "majority")):
        for label, good in (("agrees", ok), ("agrees and works on the planted violation", right)):
            c = Counter((r[key], good(r)) for r in raw)
            base.append({"check": name, "right_means": label, "n": len(raw), "pass_right": c[True, True], "pass_not": c[True, False], "fail_right": c[False, True],
                         "fail_not": c[False, False], "precision": f"{c[True, True] / (c[True, True] + c[True, False]):.2f}", "recall": f"{c[True, True] / (c[True, True] + c[False, True]):.2f}"})
        lines += [f"3. {name}, and agrees: {share(raw, ok, lambda r: r[key])}",
                  f"  passes but does not agree, per question: {dict(sorted(Counter(r['q'] for r in raw if r[key] and not ok(r)).items()))}"]

    # repaired versions that the verifier accepted
    rep = [r for r in rows if r["stage"] != "raw"]
    c = Counter(map(ok, rep))
    lines.append(f"Repairs accepted by the verifier, and the result agrees: {share(rep, ok)}; also works on the planted violation: {sum(map(right, rep))}")
    with open(out / "baselines.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, base[0])
        w.writeheader()
        w.writerows(base)

    # 4. structure
    files = {r["generation_id"]: folder.parent / r["shape_file"] for r in read(folder.parent / "shape_table.csv")}
    for r in raw:
        r["structure"] = structure(files[r["generation_id"]])
    same = total = 0
    per_question = []
    for q, mine in by.items():
        good = [r["structure"] for r in mine if right(r) and r["structure"] is not None]
        pairs = [a == b for a, b in permutations(good, 2)]
        same, total = same + sum(pairs), total + len(pairs)
        if pairs:
            per_question.append(mean(pairs))
    lines += [f"4. Two shapes for the same question that are both right have the same structure: {same} of {total} ordered pairs ({same / total:.0%}); mean over {len(per_question)} questions {mean(per_question):.0%}"]
    lines.append(f"  shapes with an embedded query: {sum('sh:select' in files[r['generation_id']].read_text(encoding='utf-8') for r in raw)} of {len(raw)}")

    # 5. question 19, weaker reading: a step without any observation must be flagged, a step with one must not
    from pyshacl import validate
    weak = Counter()
    for r in by[19]:
        text = files[r["generation_id"]].read_text(encoding="utf-8")
        cmpo = re.search(r"prefix\s+cmpo:\s*<([^>]+)>", text, re.I).group(1)
        data = Graph().parse(data=WEAK % cmpo, format="turtle")
        _, report, _ = validate(data, shacl_graph=Graph().parse(data=text, format="turtle"), inference="none", advanced=False)
        hit = {str(x).split("/")[-1] for x in report.objects(None, SH.focusNode)}
        weak[r["outcome"], "right under the weaker reading" if hit == {"without"} else f"flags {sorted(hit)}"] += 1
    lines += ["5. Question 19 on a graph with one step that has a removal-rate observation and one step without observations", *[f"  {a}: {b}: {n}" for (a, b), n in sorted(weak.items())]]

    # 6. mutants
    made = read(Path(args.mutants) / "mutants.csv")
    res = {r["generation_id"]: r for r in read(Path(args.mutants) / "mutant_results.csv")}
    kinds = Counter((m["label"], m["kind"]) for m in made)
    lines += [f"6. Mutants: {len(made)}, faulty {sum(n for (a, _), n in kinds.items() if a == 'faulty')}, harmless {sum(n for (a, _), n in kinds.items() if a == 'harmless')}; {dict(sorted(kinds.items()))}",
              f"  faulty mutants per question: {dict(sorted(Counter(int(m['question_number']) for m in made if m['label'] == 'faulty').items()))}"]
    groups = defaultdict(Counter)
    for r in raw:
        if r["q"] <= 13:
            m = res[r["generation_id"]]
            if m["runs"] == "no":
                r["mutants"] = "cannot be run"
            else:
                found, n, alarms = int(m["faulty_found"]), int(m["faulty_mutants"]), int(m["false_alarms"])
                r["mutants"] = ("all" if found == n else "none" if not found else "some") + " found, " + ("no false alarm" if not alarms else "false alarms")
                r["part"] = found / n
            groups[r["planted"]][r["mutants"]] += 1
    first = [r for r in raw if r["q"] <= 13]
    full = lambda r: r["mutants"] == "all found, no false alarm"
    lines += [f"  planted violation {a}: {dict(c)}" for a, c in sorted(groups.items())]
    lines += [f"  find every faulty mutant without a false alarm: {share(first, full)}",
              f"  agree on the graph and do so: {share(first, full, ok)}",
              f"  agree on the graph and find no faulty mutant: {sum(ok(r) and r['mutants'].startswith('none') for r in first)}",
              "  shapes that find some, but not all, or raise a false alarm: " + "; ".join(f"question {r['q']} {r['model_requested'].split('/')[-1]}: {r['mutants']} ({r['part']:.0%})" for r in first if "part" in r and not full(r) and not r["mutants"].startswith("none")),
              f"  agree, and for 1-13 also find every faulty mutant without a false alarm: {share(raw, lambda r: ok(r) and (r['q'] > 13 or full(r)))}"]

    lines.append(f"  agree, or stopped by the time limit and find every faulty mutant without a false alarm: {share(raw, lambda r: ok(r) or (r in slow and full(r)))}")
    nodes = defaultdict(list)
    for m in read(Path(args.mutants) / "mutant_nodes.csv"):
        nodes[m["generation_id"]].append(bool(m["flagged_nodes"]) == (m["label"] == "faulty"))
    lines.append(f"  the same if any flagged node counts as found (weaker rule): {sum(all(nodes[r['generation_id']]) for r in first if r['generation_id'] in nodes)}")

    # 7. embedded queries: once over the whole graph against once per focus node
    check = read(table.parent / "execution_check.csv")
    c = Counter(r["result"] for r in check)
    refused = {r["generation_id"] for r in check if r["result"] == "standard execution fails"}
    lines += [f"7. Embedded queries, {len({r['generation_id'] for r in check})} shapes on {len({r['graph'] for r in check})} small graphs, whole graph against per focus node: {dict(c)}",
              f"  same result with at least one flagged node: {sum(r['result'] == 'same' and r['flagged_whole_graph'] != '0' for r in check)}",
              f"  refused by the standard execution: {len(refused)} shapes, questions {sorted(r['q'] for r in raw if r['generation_id'] in refused)}; "
              f"agreeing shapes without them: {sum(ok(r) and r['generation_id'] not in refused for r in raw)}"]
    never = {r["generation_id"]: r["reason"][:60] for r in check if r["result"] == "not evaluated"}
    strict = lambda r: ok(r) and r["generation_id"] not in refused
    lines += [f"  cannot be run in either way: {len(never)} shapes, {dict(Counter('prefix not declared' if 'prefix' in v else 'not valid Turtle' if 'Turtle' in v else v for v in never.values()))}",
              f"  if the refused shapes count as not evaluated: agree {share(raw, strict)}; satisfied questions {share(first, strict)}; "
              f"agree and work {share(raw, lambda r: right(r) and strict(r))}"]
    real = read(table.parent / "execution_check_graph.csv")
    for name in sorted({r["result"] for r in real}):
        mine = [r for r in real if r["result"] == name]
        total = lambda k: sum(int(r[k] or 0) for r in mine)
        lines.append(f"  on a sample of nodes of the real graph, {name}: {len(mine)} shapes, {total('nodes_checked')} nodes checked, "
                     f"flagged in the study {total('flagged_in_study')}, per focus node {total('flagged_per_focus_node')}, expected {total('expected')}")
    slow = sorted(float(r["seconds"]) / int(r["nodes_checked"]) for r in real if r["result"] == "stopped in the study")
    if slow:
        hours = [x * 80619 / 3600 for x in slow]
        lines.append(f"  shapes stopped by the time limit: {slow[0]:.2f} to {slow[-1]:.2f} s per focus node, so {hours[0]:.0f} to {hours[-1]:.0f} hours for all 80,619 observations")
    (out / "numbers_extra.txt").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
