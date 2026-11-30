"""
rdflib's SPARQL parser is not thread-safe. pyparsing probes the arity of every parse action the first time it
runs it (pyparsing.core._trim_arity): it calls the action, catches the TypeError and retries with fewer
arguments. Two threads parsing at the same time both catch the error and both shorten the call, after which
the action is called with too few arguments for the rest of the process:

    Param.postParse2() missing 1 required positional argument: 'tokenList'

From then on every SPARQL parse in the process fails: Graph.query, pySHACL (its SHACL-for-SHACL check and
every sh:sparql constraint) and prepareQuery. The portal parses SPARQL from several threads (the verifier runs
rule checks in parallel), so this module puts one process-wide lock around rdflib's parse entry points.
Only parsing is serialised, which takes milliseconds; evaluation still runs in parallel. Imported for its
side effect by shacl_verifier and validation_service.
"""
import threading

from rdflib.plugins.sparql import parser as _parser, processor as _processor

_lock = threading.RLock()


def _locked(fn):
    if getattr(fn, "_rdflib_threadsafe", False):
        return fn

    def wrapper(*args, **kwargs):
        with _lock:
            return fn(*args, **kwargs)

    wrapper._rdflib_threadsafe = True
    wrapper.__name__ = fn.__name__
    wrapper.__doc__ = fn.__doc__
    return wrapper


def install() -> None:
    """Wraps parseQuery/parseUpdate in the parser module and in the processor module, which imported the
    names directly (Graph.query, prepareQuery and prepareUpdate go through the processor's copies)."""
    for mod in (_parser, _processor):
        for name in ("parseQuery", "parseUpdate"):
            setattr(mod, name, _locked(getattr(mod, name)))


install()
