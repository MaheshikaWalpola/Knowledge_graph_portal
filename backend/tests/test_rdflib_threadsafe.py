"""
rdflib's SPARQL parser breaks for the whole process when the first parses run in several threads at once
(pyparsing's one-time arity probing races). services.rdflib_threadsafe serialises parsing. The race only
exists in a fresh process, so the check runs in a subprocess.
"""
import subprocess
import sys
import textwrap
import unittest

from rdflib.plugins.sparql import parser, processor

import services.rdflib_threadsafe as ts


SCRIPT = textwrap.dedent("""
    import sys, threading
    sys.path.insert(0, %r)
    from rdflib import Graph
    if sys.argv[1] == "locked":
        import services.rdflib_threadsafe
    Q = '''SELECT $this ?value WHERE { $this <urn:p> ?param .
      ?param <http://www.w3.org/1999/02/22-rdf-syntax-ns#type>?/<http://www.w3.org/2000/01/rdf-schema#subClassOf>* ?cls .
      FILTER (?cls IN (<urn:a>, <urn:b>)) $this <urn:r> ?value . OPTIONAL { $this <urn:q> ?x }
      FILTER (!isNumeric(?value) || ?value < 0) FILTER NOT EXISTS { $this <urn:z> ?zz } }'''
    g = Graph(); errors = []
    def work():
        try:
            list(g.query(Q))
        except Exception as e:
            errors.append(str(e))
    ts = [threading.Thread(target=work) for _ in range(12)]
    [t.start() for t in ts]; [t.join() for t in ts]
    list(g.query(Q))            # the parser must still work afterwards
    print(len(errors))
""")


def run_in_fresh_process(mode: str) -> str:
    import os
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    res = subprocess.run([sys.executable, "-c", SCRIPT % root, mode], capture_output=True, text=True, timeout=120)
    return (res.stdout.strip().splitlines() or [""])[-1] + ("" if res.returncode == 0 else " EXIT " + res.stderr[-200:])


class TestRdflibThreadsafe(unittest.TestCase):

    def test_parse_entry_points_are_locked(self):
        for mod in (parser, processor):
            for name in ("parseQuery", "parseUpdate"):
                self.assertTrue(getattr(getattr(mod, name), "_rdflib_threadsafe", False), f"{mod.__name__}.{name}")
        before = processor.parseQuery
        ts.install()                                    # idempotent: no double wrapping
        self.assertIs(processor.parseQuery, before)

    def test_parallel_first_parses_succeed_with_the_lock(self):
        self.assertEqual(run_in_fresh_process("locked"), "0")

    def test_without_the_lock_the_race_is_real(self):
        # Documents the failure the lock prevents; rdflib 7.3 / pyparsing 3.2 fail every time here.
        out = run_in_fresh_process("unlocked")
        self.assertNotEqual(out, "0")


if __name__ == "__main__":
    unittest.main()
