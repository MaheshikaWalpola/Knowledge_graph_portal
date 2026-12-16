#!/usr/bin/env python3
"""
Item 4 of the paper data, part 2: one row per generated shape, plus one row per run.
Joins the generation log and the run log (MongoDB, read only), the results of run_shapes_on_graph.py, the expected
results of check_expected_results.py and the AI-check results printed in the portal's PDF reports.

Writes into --out:  shape_table.csv, run_table.csv   (rebuilt on every call, so it can run while the graph run goes on)
"not recorded" = the portal did not store it and no report shows it.  "pending" = not run on the graph yet.
"""
import argparse
import csv
import gzip
import json
import re
import subprocess
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path

from run_shapes_on_graph import ROOT, load_rows, shape_hash  # also puts backend/ on the path
from questions import EXPECTED, QUESTIONS
from rdflib import OWL, RDF, RDFS, Graph, URIRef
from check_expected_results import find_graphs, select
from services.shacl_verifier import SHACLVerifier
from services.shape_text import parse_shape
from run_shapes_on_graph import PREFIXES_KNOWN

NR = "not recorded"
LABELS = {"Verified by AI": "verified", "Fixed by AI": "repaired", "AI could not verify": "unverified", "Not checked by AI": "not checked"}


def squash(text):
    return re.sub(r"[^a-z0-9]", "", text.lower())


KEYS = {squash(q)[:30]: i for i, q in enumerate(QUESTIONS, 1)}


def question_of(text):
    return KEYS.get(squash(text)[:30])


def read_pdf(path):
    """Header values and, per question, what the report prints about the AI check."""
    text = subprocess.run(["pdftotext", "-layout", "-enc", "UTF-8", str(path), "-"], capture_output=True, check=True).stdout.decode("utf-8")
    head = re.sub(r"\s+", " ", text[:3500])
    info = {"file": path.name,
            "time": datetime.strptime(re.search(r"Generated: (\d{4}-\d\d-\d\d \d\d:\d\d)", head).group(1), "%Y-%m-%d %H:%M"),
            "flagged": int(re.search(r"Flagged Problems: ([\d,]+)", head).group(1).replace(",", "")),
            "rules": int(re.search(r"Rules Tested: (\d+)", head).group(1)),
            "counts": tuple(map(int, re.search(r"AI Verification: (\d+) verified, (\d+) fixed by AI, (\d+) could", head).groups())),
            "questions": {}}
    body, _, passed = text.partition("Passed Checks (")
    blocks = re.split(r"(?m)^\s*#\d+\. ", body)[1:]
    for b in blocks:
        q = question_of(b.split("   ")[0])
        if not q:
            continue
        flat = re.sub(r"\s+", " ", b)
        tests = re.search(r"Tests passed: (\d+) of (\d+)", flat)
        verdict = re.search(r"Verdict: (\w+)", flat)
        status = None
        if "Verified by AI" in flat[:400]:
            status = "verified"
        elif "Fixed by AI" in flat[:400]:
            status = "repaired"
        elif "AI could not verify" in flat[:400] or "could not confirm" in flat:
            status = "unverified"
        elif "flags almost every item" in flat[:400]:
            status = "verified"     # the report always prints advice for an unverified rule; here there is none
        info["questions"][q] = {"status": status, "tests": tests.groups() if tests else None, "verdict": verdict.group(1) if verdict else None}
    labels = [LABELS[m] for m in re.findall("|".join(LABELS), passed)]
    flat = squash(passed)
    # a question can be listed twice when the model wrote a helper shape with the same label; the first entry counts
    found = sorted((m.start(), q) for k, q in KEYS.items() for m in re.finditer(k, flat))
    extra = flat.find("eachcmpobservation")
    if extra >= 0:
        found = sorted(found + [(extra, 0)])
    info["passed_ok"] = len(labels) == len(found)
    if info["passed_ok"]:
        for (_, q), label in zip(found, labels):
            if q and q not in info["questions"]:
                info["questions"][q] = {"status": label, "tests": None, "verdict": None}
    return info


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--out", required=True)
    p.add_argument("--reports", default=str(ROOT / "validation_reports"))
    p.add_argument("--schema", default="CMPO_V2_682677")
    args = p.parse_args()
    out = Path(args.out)

    rounds, runs = load_rows()
    log = out / "graph_runs.jsonl"
    graph = {d["shape_hash"]: d for d in map(json.loads, open(log, encoding="utf-8"))} if log.exists() else {}
    expected = defaultdict(set)
    for r in csv.DictReader(open(out / "violating_nodes.csv", encoding="utf-8-sig")):
        expected[int(r["question_number"])].add(r["node"])

    onto = Graph()
    for b in select("SELECT ?s ?p ?o WHERE { GRAPH <%s> { ?s ?p ?o } FILTER(isIRI(?s) && isIRI(?o)) }" % find_graphs(args.schema)[1]):
        onto.add(tuple(URIRef(b[k]["value"]) for k in "spo"))
    known = SHACLVerifier.extract_ontology_terms(onto)
    checker = SHACLVerifier.__new__(SHACLVerifier)

    def unknown_terms(ttl):
        """Terms in targets, paths and classes (the portal's check), plus the IRIs written inside sh:select."""
        shapes, used, _ = parse_shape(ttl or "", PREFIXES_KNOWN)
        if shapes is None or not len(shapes):
            return None
        bad = set(checker.check_grounding(used, known))
        for q in shapes.objects(None, URIRef("http://www.w3.org/ns/shacl#select")):
            for iri in re.findall(r"<(https?://[^>\s]+)>", str(q)):
                if iri.startswith(PREFIXES_KNOWN["cmpo"]) and iri not in known:
                    bad.add(iri)
            for name in re.findall(r"\bcmpo:([A-Za-z_]\w*)", str(q)):
                if PREFIXES_KNOWN["cmpo"] + name not in known:
                    bad.add(PREFIXES_KNOWN["cmpo"] + name)
        return sorted(t.split("/")[-1].split("#")[-1] for t in bad)

    # each report belongs to the run of the same model with the same number of flagged problems that ended just before it
    reports = {}
    free = [read_pdf(f) for f in sorted(Path(args.reports).glob("*.pdf"))]
    pairs = []
    for rs in rounds:
        rid, model = rs[0]["round_id"], rs[0]["model_id"]
        for v in runs.get(rid, []):
            if v["step"] == "validation" and v.get("detail"):
                end = v["finished_at"] if isinstance(v["finished_at"], datetime) else datetime.fromisoformat(str(v["finished_at"]))
                end = end.replace(tzinfo=None)
                for i, r in enumerate(free):
                    if squash(model.split("/")[-1]) in squash(r["file"]) and r["flagged"] == v["detail"]["violation_count"]:
                        gap = r["time"] - end
                        if timedelta(minutes=-2) <= gap <= timedelta(hours=30):
                            pairs.append((gap, i, rid))
    used = set()
    for _, i, rid in sorted(pairs):
        if i not in used and rid not in reports:
            used.add(i)
            reports[rid] = free[i]
    print("reports:", len(free), "matched to a run:", len(reports), "| not matched:", [r["file"] for i, r in enumerate(free) if i not in used])

    repeat, shape_rows, run_rows = Counter(), [], []
    for rs in rounds:
        raw = sorted((r for r in rs if r["stage"] == "raw"), key=lambda r: QUESTIONS.index(r["statement_text"]))
        first = raw[0]
        steps = {v["step"]: v for v in runs.get(first["round_id"], [])}
        ver, val = steps.get("shacl_verification"), steps.get("validation")
        complete = bool(ver and ver["status"] == "completed" and val and val["status"] == "completed" and val.get("detail"))
        key = (first["model_id"], first["prompt_version"])
        repeat[key] += 1
        rep_of = {r["repair_of"]: r for r in rs if r["stage"] == "repaired"}
        report = reports.get(first["round_id"])
        pdf = dict(report["questions"]) if report else {}
        if report:      # one status hidden behind another message in the report can follow from the report's own totals
            have = Counter(x["status"] for x in pdf.values())
            for q, x in pdf.items():
                if x["status"] == "verified" and next(r for r in raw if QUESTIONS.index(r["statement_text"]) + 1 == q)["generation_id"] in rep_of:
                    x["status"] = "repaired"
            have = Counter(x["status"] for x in pdf.values())
            open_q = [q for q in range(1, 21) if pdf.setdefault(q, {"status": None, "tests": None, "verdict": None})["status"] is None]
            for q in open_q:
                if next(r for r in raw if QUESTIONS.index(r["statement_text"]) + 1 == q)["generation_id"] in rep_of:
                    pdf[q]["status"] = "repaired"
                    have["repaired"] += 1
            open_q = [q for q in open_q if pdf[q]["status"] is None]
            missing = [report["counts"][0] - have["verified"], report["counts"][2] - have["unverified"]]
            if open_q and sum(missing) == len(open_q) and 0 in missing:
                for q in open_q:
                    pdf[q]["status"] = "verified" if missing[0] else "unverified"
        stats = Counter()
        for r in raw + [x for x in rs if x["stage"] == "repaired"]:
            q = QUESTIONS.index(r["statement_text"]) + 1
            h = shape_hash(r["shape_ttl"])
            g = graph.get(h)
            bad = unknown_terms(r["shape_ttl"])
            flagged, verdict = None, "pending"
            if g:
                if g["status"] != "evaluated":
                    verdict = "not evaluated"
                else:
                    flagged = set(filter(None, gzip.open(out / "flagged_nodes" / f"{h}.txt.gz", "rt", encoding="utf-8").read().split("\n")))
                    if not g["focus_nodes"]:
                        verdict = "vacuous"
                    elif flagged == expected[q]:
                        verdict = "agrees"
                    else:
                        verdict = " and ".join(w for w, c in (("misses", expected[q] - flagged), ("over-flags", flagged - expected[q])) if c)
            a = pdf.get(q, {})
            status = a.get("status") or ("repaired" if (r["generation_id"] in rep_of or r["stage"] == "repaired") else None)
            if not ver:
                status = "verifier not run"
            row = {
                "question_number": q, "question": r["statement_text"], "model_requested": r["model_id"], "model_returned": r.get("model_id_returned") or NR,
                "prompt_version": r["prompt_version"], "repeat_number": repeat[key], "run_complete": "yes" if complete else "no",
                "stage": r["stage"], "parses_as_turtle": "yes" if r["parse_ok"] else "no",
                "valid_shacl": "yes" if r["shacl_valid"] else "no",
                "only_ontology_terms": "not checkable" if bad is None else ("no" if bad else "yes"), "unknown_terms": " ".join(bad or []),
                "prefixes_added_before_run": "" if not g else ("yes" if g.get("prefixes_added") else "no"),
                "graph_run_status": g["status"] if g else "pending", "not_evaluated_reason": g["reason"] if g else "",
                "target_kinds": " ".join(g.get("target_kinds", [])) if g else "",
                "focus_nodes": g.get("focus_nodes", "") if g else "pending",
                "flagged_nodes": len(flagged) if flagged is not None else ("" if g else "pending"),
                "flagged_portal_way": g.get("flagged_portal_way", "") if g else "pending",
                "flagged_ids_file": f"flagged_nodes/{h}.txt.gz" if flagged else "",
                "expected_violating_nodes": len(expected[q]), "flagged_and_expected": len(flagged & expected[q]) if flagged is not None else "",
                "compared_with_expected": verdict,
                "verifier_model": ver["model_id"] if ver else "verifier not run", "verifier_final_status": status or NR,
                "verifier_tests_passed": a["tests"][0] if a.get("tests") else NR, "verifier_tests_total": a["tests"][1] if a.get("tests") else NR,
                "verifier_back_translation": a.get("verdict") or NR,
                "report_file": report["file"] if report else "no report", "round_id": r["round_id"], "generation_id": r["generation_id"],
                "repair_of": r.get("repair_of") or "", "error_in_log": r.get("error") or "", "created_at_utc": str(r["created_at"])[:19],
                "generation_seconds": round((r.get("duration_ms") or 0) / 1000, 1),
            }
            shape_rows.append(row)
            if r["stage"] == "raw":
                stats[verdict] += 1
                stats["status:" + row["verifier_final_status"]] += 1
                stats["terms"] += row["only_ontology_terms"] == "yes"
        d = (ver or {}).get("detail") or {}
        check = "no report"
        if report:
            over = [s for s in ("verified", "repaired", "unverified") if stats["status:" + s] > d.get(s, 0)]
            check = "conflict" if over else (f"yes, {stats['status:' + NR]} not shown" if stats["status:" + NR] else "yes")
        minutes = {s: round((steps[s].get("duration_ms") or 0) / 60000, 1) if s in steps else "" for s in ("shacl_generation", "shacl_verification", "validation")}
        run_rows.append({
            "model": first["model_id"], "model_returned": next((r["model_id_returned"] for r in raw if r.get("model_id_returned")), NR), "provider": first["provider"],
            "prompt_version": first["prompt_version"], "repeat_number": repeat[key], "date_utc": str(min(str(r["created_at"]) for r in rs))[:16],
            "run_complete": "yes" if complete else "no", "temperature": "" if first.get("temperature") is None else first["temperature"],
            "shapes": len(raw), "parse": sum(bool(r["parse_ok"]) for r in raw), "valid_shacl": sum(bool(r["shacl_valid"]) for r in raw),
            "only_ontology_terms": stats["terms"], "verifier": ver["status"] if ver else "not run",
            "verified": d.get("verified", ""), "repaired": d.get("repaired", ""), "unverified": d.get("unverified", ""),
            "agrees": stats["agrees"], "misses": stats["misses"], "over_flags": stats["over-flags"], "misses_and_over_flags": stats["misses and over-flags"],
            "vacuous": stats["vacuous"], "not_evaluated": stats["not evaluated"], "pending": stats["pending"],
            "minutes_generation": minutes["shacl_generation"], "minutes_verification": minutes["shacl_verification"], "minutes_validation": minutes["validation"],
            "report_file": report["file"] if report else "no report", "report_labels_match_log": check, "round_id": first["round_id"]})
    for name, rows in (("shape_table.csv", shape_rows), ("run_table.csv", run_rows)):
        with open(out / name, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, rows[0].keys())
            w.writeheader()
            w.writerows(rows)
        print(name, len(rows), "rows")
    print("raw shapes:", Counter(r["compared_with_expected"] for r in shape_rows if r["stage"] == "raw"))


if __name__ == "__main__":
    main()
