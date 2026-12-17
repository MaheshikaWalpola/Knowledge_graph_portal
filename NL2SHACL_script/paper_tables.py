#!/usr/bin/env python3
"""
Makes the three result tables of the paper and the other numbers in its text. Needs only Python, no database.

  python paper_tables.py --table <shape_table.csv> --planted <planted_results.csv> --out <folder>

Reads expected_results.csv from the folder of the shape table. The study runs are the runs in planted_results.csv.
Writes table_1.csv (models), table_2.csv (checks), table_3.csv (questions) and numbers.txt.
Intervals: 95 % bootstrap over questions (10,000 resamples, fixed seed), because shapes of one question are not independent.
"""
import argparse
import csv
import random
import sys
from collections import Counter, defaultdict
from pathlib import Path

OUTCOMES = ["agrees", "misses", "over-flags", "vacuous", "not evaluated"]


def read(path):
    return list(csv.DictReader(open(path, encoding="utf-8-sig")))


def share(rows, hit, base=lambda r: True):
    """Share of the rows in `base` that are a `hit`, with its interval."""
    by_question = defaultdict(lambda: [0, 0])
    for r in rows:
        if base(r):
            by_question[r["q"]][0] += hit(r)
        by_question[r["q"]][1] += base(r)
    a, b = (sum(v[i] for v in by_question.values()) for i in (0, 1))
    rng, questions, values = random.Random(1), sorted(by_question), []
    for _ in range(10000):
        sample = [by_question[q] for q in rng.choices(questions, k=len(questions))]
        if sum(n for _, n in sample):
            values.append(sum(h for h, _ in sample) / sum(n for _, n in sample))
    values.sort()
    low, high = values[int(.025 * len(values))], values[int(.975 * len(values)) - 1]
    return f"{a} of {b} ({a / b:.0%}, interval {low:.0%} to {high:.0%})"


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--table", required=True)
    p.add_argument("--planted", required=True)
    p.add_argument("--out", required=True)
    args = p.parse_args()
    out = Path(args.out)
    files = [out / n for n in ("table_1.csv", "table_2.csv", "table_3.csv", "numbers.txt")]
    if any(f.exists() for f in files):
        sys.exit("the tables exist already; choose another folder")
    out.mkdir(parents=True, exist_ok=True)

    planted = read(args.planted)
    works = {r["generation_id"]: r["outcome"] for r in planted}
    runs = {r["round_id"] for r in planted}
    rows = [r for r in read(args.table) if r["round_id"] in runs]
    for r in rows:
        r["q"], r["planted"] = int(r["question_number"]), works.get(r["generation_id"], "")
        r["static"] = all(r[c] == "yes" for c in ("parses_as_turtle", "valid_shacl", "only_ontology_terms"))
    raw = [r for r in rows if r["stage"] == "raw"]
    questions = {int(r["question_number"]): r for r in read(Path(args.table).parent / "expected_results.csv")}
    satisfied, violated = [r for r in raw if r["q"] <= 13], [r for r in raw if r["q"] > 13]

    def ok(r):
        return r["compared_with_expected"] == "agrees"

    def verified(r):
        return r["verifier_final_status"] == "verified"

    def ok_planted(r):
        return ok(r) and (r["q"] > 13 or r["planted"] == "works")

    def reaches(r):
        return r["compared_with_expected"] not in ("not evaluated", "vacuous")

    def right_direction(r):
        """The shape runs and flags something exactly when the graph violates the question."""
        return reaches(r) and (int(r["flagged_nodes"]) > 0) == (r["q"] > 13)

    table_1 = []
    for m in [*sorted({r["model_requested"] for r in raw}), "All"]:
        mine = [r for r in raw if m in ("All", r["model_requested"])]
        count = Counter(r["compared_with_expected"] for r in mine)
        table_1.append({"model": m, "n": len(mine), "static": sum(r["static"] for r in mine), **{o: count[o] for o in OUTCOMES},
                        "agrees_violated_questions": f"{sum(ok(r) for r in mine if r['q'] > 13)} of {sum(r['q'] > 13 for r in mine)}",
                        "works_on_planted_violation": f"{sum(r['planted'] == 'works' for r in mine)} of {sum(r['q'] <= 13 for r in mine)}"})

    table_2 = []
    for name, passed, base in [
            ("RDF syntax", lambda r: r["parses_as_turtle"] == "yes", raw),
            ("SHACL meta-shapes", lambda r: r["valid_shacl"] == "yes", raw),
            ("Grounding", lambda r: r["only_ontology_terms"] == "yes", [r for r in raw if r["only_ontology_terms"] != "not checkable"]),
            ("All static checks", lambda r: r["static"], raw),
            *[(label, verified, [r for r in part if r["verifier_final_status"] != "not recorded"])
              for label, part in (("Verifier verified", raw), ("  satisfied questions", satisfied), ("  violated questions", violated))],
            ("On the graph: runs and reaches a node", reaches, raw),
            ("On the graph: and flags something only if it should", right_direction, raw)]:
        c = Counter((bool(passed(r)), ok(r)) for r in base)
        table_2.append({"check": name, "n": len(base), "pass_agrees": c[True, True], "pass_not": c[True, False], "fail_agrees": c[False, True],
                        "fail_not": c[False, False], "precision": f"{c[True, True] / (c[True, True] + c[True, False]):.2f}",
                        "recall": f"{c[True, True] / (c[True, True] + c[False, True]):.2f}"})
    table_3 = []
    for q, e in questions.items():
        mine = [r for r in raw if r["q"] == q]
        count = Counter(r["compared_with_expected"] for r in mine)
        table_3.append({"question_number": q, "question": e["question"], "violating_nodes": e["violating_nodes"], "nodes_in_scope": e["nodes_in_scope"],
                        "shapes": len(mine), **{o: count[o] for o in OUTCOMES},
                        "works_on_planted_violation": sum(r["planted"] == "works" for r in mine) if q <= 13 else ""})
    for path, table in zip(files, (table_1, table_2, table_3)):
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, table[0])
            w.writeheader()
            w.writerows(table)

    hard = {4, 10, 17, 19}
    pairs = defaultdict(list)
    for r in raw:
        pairs[r["model_requested"], r["q"]].append(r["compared_with_expected"])
    pairs = [v for v in pairs.values() if len(v) == 2]
    before = {r["generation_id"]: r for r in raw}
    repairs = [(before[r["repair_of"]], r) for r in rows if r["stage"] != "raw"]
    timeout = [r for r in raw if "did not finish" in r["not_evaluated_reason"]]
    wrong = [r for r in raw if reaches(r) and not ok(r)]
    parts = Counter(f"question {r['q']}: {int(r['flagged_nodes']) / int(questions[r['q']]['nodes_in_scope']):.1%}" for r in wrong if int(r["flagged_nodes"]))
    commercial = {r["model_requested"] for r in raw if r["model_requested"].startswith(("anthropic/", "openai/", "claude", "gpt-5"))}
    lines = [
        f"Runs: {len(runs)}, shapes: {len(raw)}",
        f"Agree, all questions: {share(raw, ok)}",
        f"Agree, satisfied questions (1-13): {share(satisfied, ok)}",
        f"Agree, violated questions (14-20): {share(violated, ok)}",
        f"Agree, violated questions without 16 and 18, where every node violates: {share([r for r in violated if r['q'] not in (16, 18)], ok)}",
        f"Work on the planted violation (1-13): {share(satisfied, lambda r: r['planted'] == 'works')}",
        f"Agree, and for 1-13 also work on the planted violation: {share(raw, ok_planted)}",
        f"Agree on the graph but miss the planted violation: {sum(ok(r) and r['planted'] == 'misses' for r in satisfied)} of {sum(map(ok, satisfied))}",
        f"Stopped by the time limit: {len(timeout)}; of these work on the planted violation: {sum(r['planted'] == 'works' for r in timeout)}",
        f"Pass all static checks and agree: {share(raw, ok, lambda r: r['static'])}",
        f"Fail a static check and agree: {sum(ok(r) and not r['static'] for r in raw)} of {sum(not r['static'] for r in raw)}",
        f"Verified and agree: {share(raw, ok, verified)}; violated questions only: {share(violated, ok, verified)}",
        f"Run, reach a node and do not agree: {len(wrong)}; flag nothing: {sum(int(r['flagged_nodes']) == 0 for r in wrong)}; "
        f"as many nodes as expected, but other ones: {sum(int(r['flagged_nodes']) == int(questions[r['q']]['violating_nodes']) for r in wrong)}",
        "Over-flagging shapes, flagged nodes as share of the nodes in scope:", *[f"  {k} ({n} shapes)" for k, n in sorted(parts.items())],
        f"Runs and reaches a node, and agrees: {share(raw, ok, reaches)}",
        f"Also flags something only if the graph violates the question, and agrees: {share(raw, ok, right_direction)}",
        *[f"{name} models agree: {share(part, ok)}; work on the planted violation: {share([r for r in part if r['q'] <= 13], lambda r: r['planted'] == 'works')}"
          for name, part in (("Commercial", [r for r in raw if r["model_requested"] in commercial]), ("Open-weight", [r for r in raw if r["model_requested"] not in commercial]))],
        f"Same outcome in both runs: {sum(a == b for a, b in pairs)} of {len(pairs)}",
        f"Disagreements in questions 4, 10, 17 and 19: {sum(not ok(r) for r in raw if r['q'] in hard)} of {sum(not ok(r) for r in raw)}",
        f"Agree in the other sixteen questions: {sum(ok(r) for r in raw if r['q'] not in hard)} of {sum(r['q'] not in hard for r in raw)}",
        f"Accepted repairs on the graph, before -> after ({len(repairs)}):",
        *[f"  {a} -> {b}: {n}" for (a, b), n in Counter((x["compared_with_expected"], y["compared_with_expected"]) for x, y in repairs).most_common()],
        "Accepted repairs on the planted violations, before -> after:",
        *[f"  {a} -> {b}: {n}" for (a, b), n in Counter((x["planted"], y["planted"]) for x, y in repairs if x["q"] <= 13).most_common()],
    ]
    files[3].write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
