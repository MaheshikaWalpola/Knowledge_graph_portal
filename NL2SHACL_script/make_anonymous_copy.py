#!/usr/bin/env python3
"""
Makes the anonymous copy of the study files for the supplemental material. The original files are not changed.
Only the runs of the study are copied: the first two complete runs per model with prompt p7.

  python NL2SHACL_script/make_anonymous_copy.py --table <folder of shape_table.csv> --planted <planted folder> --mutants <mutants folder> --out <new folder>

Reads MongoDB and GraphDB (nothing is written there). Replaces the ontology namespace, the graph ID, the server name and the word "portal", drops
the author of the ontology, and turns the PDF reports into text. At the end it searches every file for identifying words and stops
with an error if one is left. Needs the pdftotext command.
"""
import argparse
import csv
import gzip
import re
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

from run_shapes_on_graph import PREFIXES_KNOWN, ROOT, load_rows
from run_shapes_on_planted import load_ontology, study_shapes
from questions import QUESTIONS
from prompts.shacl_generation import PROMPT_VERSION, SYSTEM_PROMPT, build_user_prompt
from services.shacl_verifier import compact_schema

HERE = Path(__file__).resolve().parent
SCRIPTS = ["questions.py", "check_expected_results.py", "run_shapes_on_graph.py", "build_shape_table.py", "run_shapes_on_planted.py",
           "paper_tables.py", "check_used_properties.py", "run_mutants.py",
           "check_execution.py", "check_execution_graph.py", "paper_extra.py", "replay_on_graph.py"]
# Columns that are the same for every study run, or that only matter inside the project
DROP = {"prompt_version", "run_complete", "verifier", "verifier_model", "report_labels_match_log"}
REPLACE = [(re.compile(r"vsr\.informatik\.tu-chemnitz\.de/ontologies/", re.I), "example.org/"), (re.compile(r"\bkiste\b", re.I), "local-server"),
           (re.compile("portal"), "tool"), (re.compile("Portal"), "Tool"), (re.compile("PORTAL"), "TOOL"), (re.compile("NL2SHACL_script/"), "scripts/"),
           (re.compile(r"CMPO_V2_\d+"), "study-graph")]
# In the reports an IRI is broken after "chemnitz." at the end of a table cell; the rest stands in the next line.
REPORT = [(re.compile(r"https://vsr\.informatik\.tu-chemnitz\.(?=\s)"), "https://example.org/"), (re.compile(r"\bde/ontologies/"), "")]
IDENTIFYING = re.compile(r"chemnitz|\bvsr\b|informatik|professorship|hiwi|silos|semiim|kiste|pabasara|palihena|maheshika|hansamalee|walpola|"
                         r"KG_Portal|CMPO_V\d|knowledge_graph_portal|portal|github|(?<![\\\w])[A-Za-z]:\\|/Users/|[\w.+-]+@[\w-]+\.[a-z]{2,}", re.I)


def clean(text, extra=()):
    for pattern, new in [*REPLACE, *extra]:
        text = pattern.sub(new, text)
    return text


def read(path):
    return list(csv.DictReader(open(path, encoding="utf-8-sig")))


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--table", required=True, help="folder with the results, including those of paper_tables.py, check_used_properties.py and paper_extra.py")
    p.add_argument("--planted", required=True)
    p.add_argument("--mutants", required=True, help="folder written by run_mutants.py")
    p.add_argument("--out", required=True, help="new folder; the script stops if it exists")
    p.add_argument("--reports", default=str(ROOT / "validation_reports"))
    p.add_argument("--schema", default="CMPO_V2_682677")
    args = p.parse_args()
    table, planted, out = Path(args.table), Path(args.planted), Path(args.out)
    if out.exists():
        sys.exit(f"{out} exists already; choose a new folder")

    def write(name, text, extra=()):
        path = out / name
        path.parent.mkdir(parents=True, exist_ok=True)
        data = clean(text, extra).encode("utf-8")
        path.write_bytes(gzip.compress(data, mtime=0) if name.endswith(".gz") else data)

    def write_csv(name, rows):
        rows = [{clean(k): clean(str(v)) for k, v in r.items()} for r in rows]
        (out / name).parent.mkdir(parents=True, exist_ok=True)
        with open(out / name, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, rows[0])
            w.writeheader()
            w.writerows(rows)

    ids = {r["round_id"] for r in study_shapes(table / "shape_table.csv")}
    runs = sorted((r for r in read(table / "run_table.csv") if r["round_id"] in ids), key=lambda r: (r["model"].split("/")[-1].lower(), r["date_utc"]))
    by_model = defaultdict(list)
    for r in runs:
        by_model[r["model"]].append(r["round_id"])
    number = {rid: i for rids in by_model.values() for i, rid in enumerate(rids, 1)}
    name_of = {r["round_id"]: f"{r['model'].split('/')[-1]}_run{number[r['round_id']]}" for r in runs}
    rounds, steps = load_rows()
    logged = {str(r["generation_id"]): r["shape_ttl"] or "" for rs in rounds for r in rs}

    def row(r, **new):
        """A table row with the run number of the study and without the columns that say nothing here."""
        new = {**r, "repeat_number": number[r["round_id"]], "report_file": f"reports/{name_of[r['round_id']]}.txt", **new}
        return {"run" if k == "repeat_number" else k: v for k, v in new.items() if k not in DROP}

    # Shapes and their table. A list of flagged nodes is written once; shapes that agree flag the nodes of violating_nodes.csv.
    shapes, lists = [], {}
    for r in read(table / "shape_table.csv"):
        if r["round_id"] not in ids:
            continue
        name = f"q{int(r['question_number']):02}_{name_of[r['round_id']]}" + ("_repaired" if r["stage"] != "raw" else "")
        write(f"shapes/{name}.ttl", logged[r["generation_id"]])
        flagged = r["flagged_ids_file"] and "violating_nodes.csv"
        if flagged and r["compared_with_expected"] != "agrees":
            nodes = gzip.open(table / "flagged_nodes" / Path(r["flagged_ids_file"]).name, "rt", encoding="utf-8").read()
            if nodes not in lists:
                lists[nodes] = f"flagged_nodes/{name}.txt.gz"
                write(lists[nodes], nodes)
            flagged = lists[nodes]
        shapes.append({"shape_file": f"shapes/{name}.ttl", **row(r, flagged_ids_file=flagged)})
    if len({r["shape_file"] for r in shapes}) != len(shapes):
        sys.exit("two shapes have the same file name")
    write_csv("shape_table.csv", shapes)
    write_csv("run_table.csv", [row(r) for r in runs])
    for r in runs:
        pdf = Path(args.reports) / r["report_file"]
        text = subprocess.run(["pdftotext", "-layout", "-enc", "UTF-8", str(pdf), "-"], capture_output=True, check=True).stdout.decode("utf-8")
        write(f"reports/{name_of[r['round_id']]}.txt", text, REPORT)

    # models: all calls of a run lie between the start of the generation and the end of the verification
    def calls(rid):
        done = {s["step"]: s for s in steps[rid] if s["status"] == "completed"}
        a, b = str(done["shacl_generation"]["started_at"]), str(done["shacl_verification"]["finished_at"])
        return f"{a[:10]} {a[11:16]} to {b[:10]} {b[11:16]}"

    models = []
    for m, rids in by_model.items():
        mine = [r for r in runs if r["round_id"] in rids]
        local = mine[0]["provider"] not in ("anthropic", "openai")
        models.append({"model_requested": m.split("/")[-1], "model_returned": " | ".join(sorted({r["model_returned"] for r in mine})),
                       "access": "local inference server" if local else f"{mine[0]['provider']} API", "temperature": "0" if local else "default (not sent)",
                       "run_1_calls_utc": calls(rids[0]), "run_2_calls_utc": calls(rids[1]) if len(rids) > 1 else "no second run"})
    write_csv("models.csv", models)

    # reference results, planted violations, ontology, prompt, scripts
    for name in ("expected_results.csv", "violating_nodes.csv", "table_1.csv", "table_2.csv", "table_3.csv", "unused_properties.csv", "baselines.csv", "execution_check.csv", "execution_check_graph.csv"):
        write_csv(name, read(table / name))
    for name in ("numbers.txt", "numbers_extra.txt"):
        write(name, (table / name).read_text(encoding="utf-8"))
    for f in sorted(Path(args.mutants).glob("*.csv")):
        write(f"mutants/{f.name}", f.read_bytes().decode("utf-8"))
    for f in sorted(planted.iterdir()):
        write(f"planted_violations/{f.name}", f.read_bytes().decode("utf-8"))
    graph = load_ontology(args.schema, closure=False)
    for triple in [t for t in graph if str(t[1]).endswith(("/creator", "/contributor", "/publisher"))]:
        graph.remove(triple)
    graph.bind("cmpo", PREFIXES_KNOWN["cmpo"], replace=True)
    onto = graph.serialize(format="turtle")
    write("ontology.ttl", onto)
    write(f"prompt_{PROMPT_VERSION}_question_01.txt", f"=== SYSTEM ===\n{SYSTEM_PROMPT}\n\n=== USER ===\n{build_user_prompt(QUESTIONS[0], 0, compact_schema(onto))}")
    for name in SCRIPTS:
        write(f"scripts/{name}", (HERE / name).read_text(encoding="utf-8"))
    write("README.md", (HERE / "anonymous_README.md").read_text(encoding="utf-8"))

    def text_of(f):
        data = f.read_bytes()
        return (gzip.decompress(data) if f.suffix == ".gz" else data).decode("utf-8")

    files = [f for f in out.rglob("*") if f.is_file()]
    left = [(f.relative_to(out), m.group(0)) for f in files for m in IDENTIFYING.finditer(f.name + "\n" + text_of(f))]
    for path, word in left[:40]:
        print("LEFT:", path, repr(word))
    print(f"{len(files)} files, {len(shapes)} shapes, {len(runs)} runs -> {out}; identifying words left: {len(left)}")
    sys.exit(1 if left else 0)


if __name__ == "__main__":
    main()
