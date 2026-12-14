"""
A rule pySHACL cannot load used to end the whole validation with "Validation engine error" after the data
had been loaded: sh:path [ sh:inverseOf ... ] (Qwen), sh:qualifiedValueShape without a count (GPT-OSS), a
sh:select that is not valid SPARQL (Gemma). Each is now reported as "Not evaluated" with the reason and the
other rules are still checked. The verifier's static check names the same problems before repair.
"""
import unittest

from rdflib import Graph

from services.shacl_verifier import SHACLVerifier, shacl_structure_problem
from services.validation_service import ValidationService


PREFIXES = """
@prefix sh: <http://www.w3.org/ns/shacl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix cmpo: <https://vsr.informatik.tu-chemnitz.de/ontologies/cmpo#> .
@prefix inst: <https://vsr.informatik.tu-chemnitz.de/ontologies/cmpo/instance/> .
"""

DATA = PREFIXES + """
inst:tool1 a cmpo:Tool ; cmpo:hasToolComponent inst:ch1 .
inst:ch1 a cmpo:Chamber ; cmpo:chamberNumber 1 .
inst:ch2 a cmpo:Chamber .
"""

GOOD = """
inst:Question_1_Shape a sh:NodeShape ;
    rdfs:label "Every chamber has a chamber number." ;
    sh:targetClass cmpo:Chamber ;
    sh:property [ sh:path cmpo:chamberNumber ; sh:minCount 1 ; sh:message "Chamber number missing." ] .
"""

MALFORMED = """
inst:Question_18_Shape a sh:NodeShape ;
    rdfs:label "Is every chamber linked to its tool by cmpo:hasToolComponent?" ;
    sh:targetClass cmpo:Chamber ;
    sh:property [ sh:path [ sh:inverseOf cmpo:hasToolComponent ] ; sh:minCount 1 ; sh:class cmpo:Tool ] .
"""

WELL_FORMED_INVERSE = MALFORMED.replace("sh:inverseOf", "sh:inversePath")

QUALIFIED_WITHOUT_COUNT = """
inst:Question_19_Shape a sh:NodeShape ;
    rdfs:label "Does every tool have a chamber?" ;
    sh:targetClass cmpo:Tool ;
    sh:property [ sh:path cmpo:hasToolComponent ; sh:qualifiedValueShape [ sh:class cmpo:Chamber ] ] .
"""

INVALID_SPARQL = """
inst:Question_11_Shape a sh:NodeShape ;
    rdfs:label "Is the chamber number 0 or 1?" ;
    sh:targetClass cmpo:Chamber ;
    sh:sparql [ a sh:SPARQLConstraint ; sh:message "Chamber number is not 0 or 1." ;
        sh:select \"\"\"SELECT $this ?value WHERE { $this <https://vsr.informatik.tu-chemnitz.de/ontologies/cmpo#chamberNumber> ?value .
            FILTER (!isNumeric(?value)) || (?value != 0 && ?value != 1) }\"\"\" ] .
"""

Q = "https://vsr.informatik.tu-chemnitz.de/ontologies/cmpo/instance/Question_%d_Shape"


def rules_by_iri(report):
    return {r["shape_iri"]: r for r in report["rules"]}


class TestMalformedShapes(unittest.TestCase):

    def test_structure_problem_names_the_fix(self):
        problem = shacl_structure_problem(Graph().parse(data=PREFIXES + MALFORMED, format="turtle"))
        self.assertIn("not valid SHACL", problem)
        self.assertIn("sh:inversePath", problem)
        self.assertIsNone(shacl_structure_problem(Graph().parse(data=PREFIXES + WELL_FORMED_INVERSE, format="turtle")))

    def test_static_check_flags_it(self):
        _, problems, _ = SHACLVerifier().check_static(PREFIXES + MALFORMED, known_terms=set())
        self.assertTrue(any("sh:inversePath" in p for p in problems), problems)

    def test_malformed_rule_is_not_evaluated_and_the_rest_still_run(self):
        report = ValidationService().validate_rdf(DATA, PREFIXES + GOOD + MALFORMED)
        self.assertNotIn("error", report, report.get("error"))
        rules = rules_by_iri(report)
        self.assertEqual(rules[Q % 18]["status"], "Not evaluated")
        self.assertIn("sh:inversePath", rules[Q % 18]["advice"])
        self.assertEqual(rules[Q % 1]["status"], "Fail")              # ch2 has no chamber number
        self.assertEqual(rules[Q % 1]["failed_items_count"], 1)
        self.assertEqual(report["not_evaluated_count"], 1)
        self.assertEqual(report["gate_decision"], "Fail")           # a reliable rule failed, so the data fails

    def test_qualified_value_shape_without_count_is_not_evaluated(self):
        problem = shacl_structure_problem(Graph().parse(data=PREFIXES + QUALIFIED_WITHOUT_COUNT, format="turtle"))
        self.assertIn("qualifiedMinCount", problem)
        report = ValidationService().validate_rdf(DATA, PREFIXES + GOOD + QUALIFIED_WITHOUT_COUNT)
        self.assertNotIn("error", report, report.get("error"))
        rules = rules_by_iri(report)
        self.assertEqual(rules[Q % 19]["status"], "Not evaluated")
        self.assertEqual(rules[Q % 1]["status"], "Fail")

    def test_invalid_sparql_query_is_not_evaluated(self):
        problem = shacl_structure_problem(Graph().parse(data=PREFIXES + INVALID_SPARQL, format="turtle"))
        self.assertIn("not valid SPARQL", problem)
        _, problems, _ = SHACLVerifier().check_static(PREFIXES + INVALID_SPARQL, known_terms=set())
        self.assertTrue(any("not valid SPARQL" in p for p in problems), problems)
        report = ValidationService().validate_rdf(DATA, PREFIXES + GOOD + INVALID_SPARQL)
        self.assertNotIn("error", report, report.get("error"))
        rules = rules_by_iri(report)
        self.assertEqual(rules[Q % 11]["status"], "Not evaluated")
        self.assertIn("SPARQL", rules[Q % 11]["advice"])
        self.assertEqual(rules[Q % 1]["status"], "Fail")

    def test_well_formed_inverse_path_is_evaluated(self):
        report = ValidationService().validate_rdf(DATA, PREFIXES + WELL_FORMED_INVERSE)
        self.assertNotIn("error", report)
        rules = rules_by_iri(report)
        self.assertEqual(rules[Q % 18]["status"], "Fail")             # ch2 is not linked to a tool
        self.assertEqual(rules[Q % 18]["failed_items_count"], 1)


if __name__ == "__main__":
    unittest.main()
