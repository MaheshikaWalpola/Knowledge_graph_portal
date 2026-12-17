#!/usr/bin/env python3
"""
Writes the instance graph as one N-Triples file with the neutral namespace of the anonymous copy.

  python NL2SHACL_script/export_instance_graph.py --graph-cache <file of run_shapes_on_graph.py> --out <new file .nt.gz>

Nothing is uploaded, and make_anonymous_copy.py does not include the file: whether the graph may be published is for the authors to decide.
Stops with an error if a line still contains an identifying word.
"""
import argparse
import gzip
import pickle
import sys
from pathlib import Path

from rdflib import BNode, Literal, URIRef

from make_anonymous_copy import IDENTIFYING, clean


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--graph-cache", required=True)
    p.add_argument("--out", required=True)
    args = p.parse_args()
    out = Path(args.out)
    if out.exists():
        sys.exit(f"{out} exists already")
    rows = pickle.load(open(args.graph_cache, "rb"))["instances"]
    node = lambda kind, v: (BNode(v) if kind == "bnode" else URIRef(clean(v))).n3()
    lines = set()
    while rows:
        st, s, pred, ot, o, dt, lang = rows.pop()
        obj = Literal(clean(o), datatype=URIRef(dt) if dt else None, lang=lang).n3() if "literal" in ot else node(ot, o)
        lines.add(f"{node(st, s)} {node('uri', pred)} {obj} .\n")
    bad = [x for x in lines if IDENTIFYING.search(x)]
    if bad:
        sys.exit(f"{len(bad)} lines with an identifying word, for example {bad[0]}")
    with open(out, "wb") as raw, gzip.GzipFile(fileobj=raw, mode="wb", mtime=0, filename="") as f:
        for x in sorted(lines):
            f.write(x.encode("utf-8"))
    print(f"{len(lines)} triples, {out.stat().st_size / 1e6:.1f} MB")


if __name__ == "__main__":
    main()
