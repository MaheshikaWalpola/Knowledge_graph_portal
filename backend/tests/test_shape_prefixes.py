"""
A model sometimes returns a shape without its @prefix lines, or with them after the shape body (Claude Opus,
14 Dec 2026: rules 6 and 18 of 20). Such a shape used to be dropped silently when the shapes were merged, so the
rule vanished from Verify rules and the report said "18 rules". Now the prefixes are normalised and the parse
retried; a shape that still does not parse travels in the shapes file as a comment block, is offered to Verify
rules for AI repair, and is listed in the report as "Not evaluated" with the parser error.
"""
import asyncio
import unittest
from unittest.mock import patch

from rdflib import Graph, URIRef
from rdflib.compare import isomorphic

from services.shape_text import (append_raw_blocks, extract_raw_blocks, normalize_prefixes, parse_shape,
                                 raw_shape_block)
from services.validation_service import ValidationService


PREFIXES = """@prefix sh: <http://www.w3.org/ns/shacl#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix cmpo: <https://vsr.informatik.tu-chemnitz.de/ontologies/cmpo#> .
@prefix inst: <https://vsr.informatik.tu-chemnitz.de/ontologies/cmpo/instance/> .
"""

# Claude's rule 6 of 14 Dec: no prefix declarations at all
MISSING_PREFIXES = """inst:Question_6_Shape a sh:NodeShape ;
    rdfs:label "Is every stage label either A or B?" ;
    sh:targetClass cmpo:PolishingStep ;
    sh:property [
        sh:path cmpo:stageLabel ;
        sh:in ( "A" "B" ) ;
        sh:message "Every stage label of a polishing step must be either 'A' or 'B'."
    ] ."""

# Claude's rule 18 of 14 Dec: prefix declarations after the shape body
MISPLACED_PREFIXES = """inst:Question_18_Shape a sh:NodeShape ;
    rdfs:label "Is every chamber linked to its tool by cmpo:hasToolComponent?" ;
    sh:targetClass cmpo:Chamber ;
    sh:property [
        sh:path [ sh:inversePath cmpo:hasToolComponent ] ;
        sh:minCount 1 ;
        sh:class cmpo:Tool ;
        sh:message "Every chamber must be linked to its tool."
    ] .

""" + PREFIXES

# A bracket is missing: no prefix fix can save this one
UNRECOVERABLE = """inst:Question_2_Shape a sh:NodeShape ;
    rdfs:label "Does every chamber have a chamber number?" ;
    sh:targetClass cmpo:Chamber ;
    sh:property [ sh:path cmpo:chamberNumber ; sh:minCount 1 ."""

VALID = PREFIXES + """
inst:Question_1_Shape a sh:NodeShape ;
    rdfs:label "Does every chamber have a chamber number?" ;
    sh:targetClass cmpo:Chamber ;
    sh:property [ sh:path cmpo:chamberNumber ; sh:minCount 1 ; sh:message "Chamber number missing." ] .
"""

WITH_SPARQL_PREFIX = PREFIXES + """
inst:Question_3_Shape a sh:NodeShape ;
    sh:targetClass cmpo:Chamber ;
    sh:sparql [ a sh:SPARQLConstraint ; sh:message "Bad chamber number." ;
        sh:select \"\"\"
PREFIX cmpo: <https://vsr.informatik.tu-chemnitz.de/ontologies/cmpo#>
SELECT $this WHERE { $this cmpo:chamberNumber ?n . FILTER (?n < 0) }\"\"\" ] .
"""

DATA = PREFIXES + """
inst:tool1 a cmpo:Tool ; cmpo:hasToolComponent inst:ch1 .
inst:ch1 a cmpo:Chamber ; cmpo:chamberNumber 1 .
inst:ch2 a cmpo:Chamber .
"""

Q = "https://vsr.informatik.tu-chemnitz.de/ontologies/cmpo/instance/Question_%d_Shape"


def parsed(ttl: str) -> Graph:
    return Graph().parse(data=ttl, format="turtle")


def same(a, b) -> bool:
    """Graph equality up to blank-node renaming (every parse gives blank nodes fresh ids)."""
    return isomorphic(a if isinstance(a, Graph) else parsed(a), b if isinstance(b, Graph) else parsed(b))


def shape_of(g: Graph, number: int) -> Graph:
    """The shape of question `number` with its blank nodes, as a graph of its own."""
    from services.validation_service import _shape_subgraph
    return _shape_subgraph(g, URIRef(Q % number))


class FakeGenerator:
    """Stands in for the LLM service: returns a fixed shape text per rule."""

    def __init__(self, answers):
        self.answers = answers

    def _call_kiste(self, messages, json_mode=False, temperature=0.7, model_override=None):
        user = messages[-1]["content"]
        for rule, text in self.answers.items():
            if rule in user:
                return text
        raise AssertionError("unexpected rule")


def run(agen):
    async def collect():
        return [e async for e in agen]
    return asyncio.run(collect())


class TestPrefixNormalisation(unittest.TestCase):

    def test_missing_prefixes_are_added_and_the_shape_parses(self):
        g, text, err = parse_shape(MISSING_PREFIXES)
        self.assertIsNone(err)
        self.assertTrue(text.startswith("@prefix"))
        self.assertTrue(same(g, PREFIXES + MISSING_PREFIXES))

    def test_misplaced_prefixes_are_moved_to_the_top(self):
        self.assertRaises(Exception, Graph().parse, data=MISPLACED_PREFIXES, format="turtle")
        g, text, err = parse_shape(MISPLACED_PREFIXES)
        self.assertIsNone(err)
        lines = text.splitlines()
        self.assertTrue(all(ln.startswith("@prefix") for ln in lines[:5]), lines[:5])
        self.assertFalse(any(ln.startswith("@prefix") for ln in lines[5:]))
        self.assertTrue(same(g, PREFIXES + MISPLACED_PREFIXES.replace(PREFIXES, "")))

    def test_ontology_prefixes_are_known_too(self):
        shape = "inst:Question_9_Shape a sh:NodeShape ; sh:targetClass ex:Thing ."
        self.assertIsNone(parse_shape(shape)[0])
        g, _, err = parse_shape(shape, known={"ex": "http://example.org/"})
        self.assertIsNone(err)
        self.assertIn("http://example.org/Thing", {str(o) for o in g.objects()})

    def test_unrecoverable_syntax_error_keeps_the_original_text_and_names_the_real_error(self):
        g, text, err = parse_shape(UNRECOVERABLE)
        self.assertIsNone(g)
        self.assertEqual(text, UNRECOVERABLE)          # the model's text is preserved for repair
        self.assertNotIn("Prefix", err)                  # not the misleading "prefix not bound" error
        self.assertIn("Bad syntax", err)

    def test_valid_shape_is_returned_unchanged(self):
        g, text, err = parse_shape(VALID)
        self.assertIsNone(err)
        self.assertEqual(text, VALID)
        self.assertEqual(normalize_prefixes(VALID).strip(), VALID.strip())

    def test_prefix_line_inside_a_sparql_string_stays_there(self):
        text = normalize_prefixes(WITH_SPARQL_PREFIX)
        self.assertIn("\nPREFIX cmpo:", text)
        self.assertTrue(same(text, WITH_SPARQL_PREFIX))

    def test_raw_block_round_trip(self):
        block = raw_shape_block(1, "Does every chamber have a chamber number?", UNRECOVERABLE, "Bad syntax\n(x)")
        shapes = append_raw_blocks(VALID, {1: {"rule": "Does every chamber have a chamber number?",
                                               "ttl": UNRECOVERABLE, "error": "Bad syntax (x)"}})
        self.assertIn(block, shapes)
        self.assertTrue(same(shapes, VALID))   # the block is comments only
        for text in (shapes, shapes.replace("\n", "\r\n")):
            blocks = extract_raw_blocks(text)
            self.assertEqual(list(blocks), [1])
            self.assertEqual(blocks[1]["ttl"], UNRECOVERABLE)
            self.assertEqual(blocks[1]["rule"], "Does every chamber have a chamber number?")
            self.assertEqual(blocks[1]["error"], "Bad syntax (x)")


class TestGenerationKeepsEveryRule(unittest.TestCase):

    RULES = ["Does every chamber have a chamber number?", "Is every stage label either A or B?",
             "Is every chamber linked to its tool by cmpo:hasToolComponent?", "Unfixable rule"]

    def generate(self):
        svc = ValidationService()
        svc.llm = FakeGenerator({self.RULES[0]: VALID, self.RULES[1]: MISSING_PREFIXES,
                                 self.RULES[2]: MISPLACED_PREFIXES, self.RULES[3]: UNRECOVERABLE})
        events = run(svc.generate_shacl_shapes_stream(self.RULES, schema_content=PREFIXES, verify=False))
        return events[-1]

    def test_recovered_shapes_are_merged_and_the_unfixable_one_is_kept_as_a_block(self):
        final = self.generate()
        self.assertEqual(final["status"], "completed")
        g = Graph().parse(data=final["shacl_ttl"], format="turtle")
        subjects = {str(s) for s in g.subjects(unique=True) if "Question_" in str(s)}
        self.assertEqual(subjects, {Q % 1, Q % 6, Q % 18})
        self.assertTrue(same(shape_of(g, 1), VALID))                              # the valid shape is unchanged
        blocks = extract_raw_blocks(final["shacl_ttl"])
        self.assertEqual(list(blocks), [3])
        self.assertEqual(blocks[3]["rule"], "Unfixable rule")
        self.assertEqual(blocks[3]["ttl"], UNRECOVERABLE)
        self.assertIn("Bad syntax", blocks[3]["error"])


class TestVerifyRulesSeesRawBlocks(unittest.TestCase):

    RULES = ["Does every chamber have a chamber number?", "Unfixable rule"]
    SHAPES = append_raw_blocks(VALID, {1: {"rule": "Unfixable rule", "ttl": UNRECOVERABLE, "error": "Bad syntax"}})
    REPAIRED = PREFIXES + """
inst:Question_2_Shape a sh:NodeShape ;
    rdfs:label "Unfixable rule" ;
    sh:targetClass cmpo:Chamber ;
    sh:property [ sh:path cmpo:chamberNumber ; sh:minCount 1 ] .
"""

    def verify(self, outcome):
        svc = ValidationService()
        seen = {}

        def fake_verify_and_repair(rule_text, initial_shape_ttl, **kwargs):
            seen[rule_text] = initial_shape_ttl
            if rule_text == "Unfixable rule":
                return outcome
            return {"rule_text": rule_text, "shape_ttl": initial_shape_ttl, "verification": "verified",
                    "attempts": 1, "unknown_terms": [], "failed_examples": [], "reason": ""}

        with patch.object(svc.verifier, "verify_and_repair", side_effect=fake_verify_and_repair):
            events = run(svc.verify_shacl_shapes_stream(self.RULES, self.SHAPES, schema_content=PREFIXES))
        return events[-1], seen

    def test_the_raw_shape_is_handed_to_the_repair_step(self):
        final, seen = self.verify({"rule_text": "Unfixable rule", "shape_ttl": self.REPAIRED, "verification": "repaired",
                                   "attempts": 2, "unknown_terms": [], "failed_examples": [], "reason": ""})
        self.assertEqual(seen["Unfixable rule"], UNRECOVERABLE)
        self.assertEqual(final["verification_map"]["1"]["verification"], "repaired")
        self.assertEqual(extract_raw_blocks(final["shacl_ttl"]), {})               # block replaced by the shape
        g = Graph().parse(data=final["shacl_ttl"], format="turtle")
        self.assertTrue(same(shape_of(g, 2), self.REPAIRED))
        self.assertTrue(same(shape_of(g, 1), VALID))

    def test_an_unrepaired_raw_shape_stays_in_the_file(self):
        final, _ = self.verify({"rule_text": "Unfixable rule", "shape_ttl": UNRECOVERABLE, "verification": "unverified",
                                "attempts": 2, "unknown_terms": [], "failed_examples": [],
                                "reason": "The shape is not valid Turtle: Bad syntax"})
        self.assertEqual(final["verification_map"]["1"]["verification"], "unverified")
        blocks = extract_raw_blocks(final["shacl_ttl"])
        self.assertEqual(blocks[1]["ttl"], UNRECOVERABLE)
        self.assertTrue(same(shape_of(parsed(final["shacl_ttl"]), 1), VALID))


class TestReportAccountsForEveryRule(unittest.TestCase):

    def test_unparsed_rule_is_listed_as_not_evaluated(self):
        shapes = append_raw_blocks(VALID, {1: {"rule": "Unfixable rule", "ttl": UNRECOVERABLE, "error": "Bad syntax at line 4"}})
        v_map = {"1": {"rule_text": "Unfixable rule", "verification": "unverified", "attempts": 2,
                       "reason": "The shape is not valid Turtle: Bad syntax"}}
        report = ValidationService().validate_rdf(DATA, shapes, verification_metadata=v_map)
        self.assertNotIn("error", report, report.get("error"))
        self.assertEqual(report["total_questions"], 2)
        by_number = {r["question_number"]: r for r in report["rules"]}
        self.assertEqual(by_number[1]["status"], "Fail")                          # ch2 has no chamber number
        self.assertEqual(by_number[1]["failed_items_count"], 1)
        self.assertEqual(by_number[2]["status"], "Not evaluated")
        self.assertEqual(by_number[2]["label"], "Unfixable rule")
        self.assertEqual(by_number[2]["verification"], "unverified")
        self.assertIn("not valid Turtle: Bad syntax at line 4", by_number[2]["advice"])
        self.assertEqual(report["not_evaluated_count"], 1)
        self.assertEqual([r["question_number"] for r in report["rules"]], [1, 2])

    def test_a_block_is_ignored_once_a_real_shape_with_that_number_exists(self):
        shapes = append_raw_blocks(VALID, {0: {"rule": "old copy", "ttl": UNRECOVERABLE, "error": "Bad syntax"}})
        report = ValidationService().validate_rdf(DATA, shapes)
        self.assertEqual(report["total_questions"], 1)
        self.assertEqual(report["rules"][0]["status"], "Fail")

    def test_valid_shapes_alone_are_unaffected(self):
        report = ValidationService().validate_rdf(DATA, VALID)
        self.assertEqual(report["total_questions"], 1)
        self.assertEqual(report["rules"][0]["status"], "Fail")
        self.assertEqual(report["not_evaluated_count"], 0)


if __name__ == "__main__":
    unittest.main()
