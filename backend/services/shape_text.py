"""
Text-level repair and preservation of generated SHACL shapes, independent of the model that wrote them.

Models sometimes return a shape whose Turtle is almost right: the @prefix lines are missing or written after the
shape body. Such a shape failed rdflib's parse and was then dropped silently when the shapes were merged, so the
rule vanished from Verify rules and from the final report. Two helpers close that gap:

* normalize_prefixes / parse_shape: move misplaced prefix declarations to the top, add the standard declarations a
  shape uses but does not declare, and parse again.
* raw_shape_block / extract_raw_blocks: a shape that still does not parse is carried inside the shapes file as a
  comment block that keeps the rule number, the rule text, the parser error and the original text. Verify rules
  picks such blocks up for AI repair, and the validation report lists them as "Not evaluated".
"""
import re
from typing import Dict, Optional, Tuple

from rdflib import Graph

# Vocabularies every generated shape may use (the same set the generation prompt declares)
STANDARD_PREFIXES: Dict[str, str] = {
    "rdf": "http://www.w3.org/1999/02/22-rdf-syntax-ns#",
    "rdfs": "http://www.w3.org/2000/01/rdf-schema#",
    "owl": "http://www.w3.org/2002/07/owl#",
    "xsd": "http://www.w3.org/2001/XMLSchema#",
    "sh": "http://www.w3.org/ns/shacl#",
    "sosa": "http://www.w3.org/ns/sosa/",
    "ssn": "http://www.w3.org/ns/ssn/",
    "cmpo": "https://vsr.informatik.tu-chemnitz.de/ontologies/cmpo#",
    "inst": "https://vsr.informatik.tu-chemnitz.de/ontologies/cmpo/instance/",
}

_PREFIX_LINE = re.compile(r"^[ \t]*(?:@prefix[ \t]+(\S*):[ \t]*<([^>]*)>[ \t]*\.|PREFIX[ \t]+(\S*):[ \t]*<([^>]*)>)[ \t]*$",
                          re.IGNORECASE | re.MULTILINE)
_STRING = re.compile(r'"""[\s\S]*?"""|\'\'\'[\s\S]*?\'\'\'|"(?:[^"\\\n]|\\.)*"|\'(?:[^\'\\\n]|\\.)*\'')
_IRI = re.compile(r"<[^>\s]*>")
_COMMENT = re.compile(r"#[^\n]*")
_QNAME = re.compile(r"(?<![\w:./-])([A-Za-z][\w.-]*):(?=[A-Za-z_(\[]|\s|$)")

_BLOCK_START = "# RAW-SHAPE Question_"
_BLOCK_END = "# END-RAW-SHAPE Question_"
_BLOCK = re.compile(
    r"^# RAW-SHAPE Question_(\d+)[^\n]*\n# rule: ([^\n]*)\n# error: ([^\n]*)\n([\s\S]*?)^# END-RAW-SHAPE Question_\1[ \t]*$",
    re.MULTILINE)


def prefixes_from_text(text: str) -> Dict[str, str]:
    """Prefix declarations found anywhere in a Turtle text (first declaration of a prefix wins)."""
    found: Dict[str, str] = {}
    for m in _PREFIX_LINE.finditer(text):
        pfx, ns = (m.group(1), m.group(2)) if m.group(1) is not None else (m.group(3), m.group(4))
        found.setdefault(pfx, ns)
    return found


def used_prefixes(body: str) -> set:
    """Prefix names used in qualified names of a Turtle body (strings, IRIs and comments ignored)."""
    cleaned = _COMMENT.sub(" ", _IRI.sub(" ", _STRING.sub(" ", body)))
    return {m.group(1) for m in _QNAME.finditer(cleaned)}


def normalize_prefixes(ttl: str, known: Optional[Dict[str, str]] = None) -> str:
    """
    Returns the shape with every prefix declaration at the top: misplaced ones are moved there and the standard
    (plus `known`, e.g. the ontology's) declarations the body uses without declaring are added. Nothing else
    changes. Prefix lines inside string literals (e.g. a SPARQL PREFIX in sh:select) are left where they are.
    """
    protected = [(m.start(), m.end()) for m in _STRING.finditer(ttl)]

    def in_string(pos: int) -> bool:
        return any(a <= pos < b for a, b in protected)

    declared: Dict[str, str] = {}
    body_parts, last = [], 0
    for m in _PREFIX_LINE.finditer(ttl):
        if in_string(m.start()):
            continue
        pfx, ns = (m.group(1), m.group(2)) if m.group(1) is not None else (m.group(3), m.group(4))
        declared.setdefault(pfx, ns)
        body_parts.append(ttl[last:m.start()])
        last = m.end()
    body_parts.append(ttl[last:])
    body = "".join(body_parts).strip("\r\n")

    candidates = dict(STANDARD_PREFIXES)
    candidates.update(known or {})
    for pfx in sorted(used_prefixes(body)):
        if pfx not in declared and pfx in candidates:
            declared[pfx] = candidates[pfx]

    lines = [f"@prefix {p}: <{ns}> ." for p, ns in declared.items()]
    return "\n".join(lines) + ("\n\n" + body.strip() if body.strip() else "")


def parse_shape(ttl: str, known: Optional[Dict[str, str]] = None) -> Tuple[Optional[Graph], str, Optional[str]]:
    """
    Parses a generated shape. Text that parses as it is comes back unchanged; otherwise the prefixes are
    normalised and the parse retried. Returns (graph or None, the text to use from now on, parser error or None).
    When even the normalised text fails, the ORIGINAL text is returned, so the model's output is preserved for
    AI repair, together with the error of the normalised parse (the real syntax error, not the missing prefix).
    """
    try:
        g = Graph()
        g.parse(data=ttl, format="turtle")
        return g, ttl, None
    except Exception as first:
        error = str(first)
    fixed = normalize_prefixes(ttl, known)
    if fixed != ttl:
        try:
            g = Graph()
            g.parse(data=fixed, format="turtle")
            return g, fixed, None
        except Exception as second:
            error = str(second)
    return None, ttl, error


def _one_line(text: str, limit: int) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()[:limit]


def raw_shape_block(index: int, rule: str, ttl: str, error: str) -> str:
    """Comment block carrying an unparseable shape of rule `index` (0-based) through the shapes file."""
    n = index + 1
    raw_lines = [("# " + ln) if ln.strip() else "#" for ln in (ttl or "").strip().splitlines()]
    return "\n".join([
        f"{_BLOCK_START}{n} | not valid Turtle, kept for AI repair (Verify rules) or manual fixing",
        f"# rule: {_one_line(rule, 500)}",
        f"# error: {_one_line(error, 300)}",
        *raw_lines,
        f"{_BLOCK_END}{n}",
    ])


def extract_raw_blocks(text: str) -> Dict[int, Dict[str, str]]:
    """Raw-shape blocks in a shapes file: {0-based rule index: {"rule", "error", "ttl"}}."""
    blocks: Dict[int, Dict[str, str]] = {}
    if not text or _BLOCK_START not in text:
        return blocks
    for m in _BLOCK.finditer(text.replace("\r\n", "\n")):
        raw = "\n".join(re.sub(r"^# ?", "", ln) for ln in m.group(4).splitlines())
        blocks[int(m.group(1)) - 1] = {"rule": m.group(2).strip(), "error": m.group(3).strip(), "ttl": raw.strip()}
    return blocks


def append_raw_blocks(ttl: str, blocks: Dict[int, Dict[str, str]]) -> str:
    """Shapes file text plus the raw-shape blocks, in rule order."""
    parts = [ttl.strip()] if ttl and ttl.strip() else []
    for idx in sorted(blocks):
        b = blocks[idx]
        parts.append(raw_shape_block(idx, b["rule"], b["ttl"], b["error"]))
    return "\n\n".join(parts)
