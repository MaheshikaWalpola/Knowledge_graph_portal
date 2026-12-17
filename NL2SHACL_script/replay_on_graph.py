#!/usr/bin/env python3
"""
Runs the released shapes on the instance graph again and compares the flagged nodes with the released result.

  python scripts/replay_on_graph.py --graph instance_graph.nt.gz --folder . [--only 5,17]

Needs only the released files, rdflib and pySHACL. --folder is the folder with shape_table.csv, shapes/, flagged_nodes/ and ontology.ttl.
Each embedded query of a node shape runs once over the whole graph, as in the study; the rest of the shape runs in pySHACL.
Shapes that could not be evaluated in the study are left out: those that cannot be run, and those that ran into the time limit.
"""
import argparse
import csv
import gzip
import re
import sys
import time
from collections import defaultdict
from pathlib import Path

from pyshacl import validate
from rdflib import OWL, RDF, RDFS, XSD, Graph, Namespace

SH = Namespace("http://www.w3.org/ns/shacl#")
KNOWN = {"rdf": RDF, "rdfs": RDFS, "owl": OWL, "xsd": XSD, "sh": SH, "sosa": "http://www.w3.org/ns/sosa/", "ssn": "http://www.w3.org/ns/ssn/",
         "cmpo": "https://example.org/cmpo#", "inst": "https://example.org/cmpo/instance/"}
PREFIX = re.compile(r"^[ \t]*@prefix[ \t]+(\S*):[ \t]*<([^>]*)>[ \t]*\.[ \t]*$", re.M | re.I)


def read(path):
    return list(csv.DictReader(open(path, encoding="utf-8-sig")))


def parse(ttl):
    """The shape as it was written, or with its prefix lines moved to the top and completed."""
    try:
        return Graph().parse(data=ttl, format="turtle")
    except Exception:
        known = {**KNOWN, **{k: v for k, v in reversed(PREFIX.findall(ttl))}}
        return Graph().parse(data="\n".join(f"@prefix {k}: <{v}> ." for k, v in known.items()) + "\n" + PREFIX.sub("", ttl), format="turtle")


def focus_nodes(g, shapes):
    nodes = set(shapes.objects(None, SH.targetNode))
    classes = set(shapes.objects(None, SH.targetClass)) | {s for s in shapes.subjects(RDF.type, SH.NodeShape) if (s, RDF.type, RDFS.Class) in shapes}
    for c in classes:
        for sub in set(g.transitive_subjects(RDFS.subClassOf, c)) | {c}:
            nodes.update(g.subjects(RDF.type, sub))
    for p in shapes.objects(None, SH.targetSubjectsOf):
        nodes.update(g.subjects(p, None))
    for p in shapes.objects(None, SH.targetObjectsOf):
        nodes.update(g.objects(None, p))
    return nodes


def flagged_nodes(g, shapes):
    focus = focus_nodes(g, shapes)
    prefixes = {k: str(v) for k, v in KNOWN.items() if k in ("rdf", "rdfs", "owl", "xsd", "sh", "sosa")}
    prefixes |= {str(shapes.value(d, SH.prefix)): str(shapes.value(d, SH.namespace)) for d in shapes.objects(None, SH.declare)}
    header = "".join(f"PREFIX {k}: <{v}>\n" for k, v in prefixes.items())
    found = set()
    for s, b in list(shapes.subject_objects(SH.sparql)):
        if (s, SH.path, None) not in shapes:
            found.update(row[0] for row in g.query(header + str(shapes.value(b, SH.select))) if row[0] is not None)
            shapes.remove((s, SH.sparql, b))
            shapes.remove((b, None, None))
    _, report, _ = validate(g, shacl_graph=shapes, inference="none", advanced=False)
    return {str(n) for n in (found & focus) | set(report.objects(None, SH.focusNode))}, len(focus)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--graph", required=True)
    p.add_argument("--folder", default=".")
    p.add_argument("--only", help="question numbers, for example 5,17")
    args = p.parse_args()
    folder = Path(args.folder)
    g = Graph()
    with gzip.open(args.graph, "rb") as f:
        g.parse(f, format="nt")
    print(len(g), "triples in the instance graph", flush=True)
    g.parse(folder / "ontology.ttl", format="turtle")
    for c in set(g.subjects(RDFS.subClassOf, None)):
        for a in list(g.transitive_objects(c, RDFS.subClassOf)):
            if a != c:
                g.add((c, RDFS.subClassOf, a))
    expected = defaultdict(set)
    for r in read(folder / "violating_nodes.csv"):
        expected[r["question_number"]].add(r["node"])
    rows = [r for r in read(folder / "shape_table.csv") if r["graph_run_status"] == "evaluated" and (not args.only or r["question_number"] in args.only.split(","))]
    same = 0
    for i, r in enumerate(rows, 1):
        t = time.time()
        if r["compared_with_expected"] == "agrees":
            want = expected[r["question_number"]]
        elif r["flagged_ids_file"]:
            want = set(gzip.open(folder / r["flagged_ids_file"], "rt", encoding="utf-8").read().split("\n")) - {""}
        else:
            want = set()
        got, focus = flagged_nodes(g, parse((folder / r["shape_file"]).read_text(encoding="utf-8")))
        ok = got == want and focus == int(r["focus_nodes"])
        same += ok
        print(f"{i}/{len(rows)} {'same' if ok else 'DIFFERENT'} {r['shape_file']}: {focus} focus nodes, {len(got)} flagged ({time.time() - t:.0f} s)", flush=True)
    print(f"{same} of {len(rows)} shapes flag the same nodes as in the study")


if __name__ == "__main__":
    sys.exit(main())
