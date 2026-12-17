# Supplemental material

Generated SHACL shapes, reference results and scripts for the twenty validation questions of the paper.

This is an anonymised copy. The namespace of the ontology is replaced by `https://example.org/cmpo`, the author line is
removed from the ontology, and the authoring tool and the server of the open-weight models have neutral names. The results are
not changed.

## Files

| File or folder | Content |
|---|---|
| `table_1.csv`, `table_2.csv`, `table_3.csv`, `numbers.txt` | Results per model, per check and per question, and the other numbers in the text of the paper, made by `paper_tables.py`. |
| `baselines.csv`, `numbers_extra.txt` | Agreement between shapes as a check, node-level scores, causes of failure, the second reading of question 19 and the mutants, made by `paper_extra.py`. |
| `execution_check.csv` | Each embedded query run once over the whole graph and once per focus node, on thirteen small graphs, made by `check_execution.py`. `not evaluated` (78 rows): six shapes that cannot be run in either way. |
| `execution_check_graph.csv` | The same comparison on up to 100 flagged and 100 other nodes of the instance graph per shape, made by `check_execution_graph.py`. |
| `unused_properties.csv` | For each shape, the properties it uses that never occur in the graph, made by `check_used_properties.py`. |
| `models.csv` | Requested and returned identifier of the seven models, and when they were called (UTC). |
| `expected_results.csv` | The twenty questions, the expected result, the reference query, the number of violating nodes and of nodes in scope. |
| `violating_nodes.csv` | Every node that violates a question, found with the reference queries. |
| `shape_table.csv` | One row per shape: log record, static checks, verifier result and result on the graph. |
| `run_table.csv` | One row per run: totals and durations. |
| `shapes/` | The shapes as the models returned them. Repaired versions end with `_repaired`. |
| `flagged_nodes/` | The nodes flagged by the shapes that also flag correct nodes. Equal lists are stored once. |
| `planted_violations/` | Small test graphs with one planted violation each (questions 1–13) and the result per shape. |
| `mutants/` | The rule-made faults for questions 1–13 (one changed triple each) and the result per shape, made by `run_mutants.py`. `mutant_nodes.csv` gives, for each shape and mutant, the nodes of the fault and the nodes the shape flags. |
| `ontology.ttl` | The ontology. |
| `prompt_p7_question_01.txt` | The full prompt for question 1. Other questions differ only in the question text and its number. |
| `reports/` | Text of the validation report of each run. |
| `scripts/` | The scripts that produced the tables. |

File names contain the question, the model and the run, for example `q04_gpt-5.5_run2.ttl`.

## Runs

The study uses the first two complete runs of each of the seven models with the final prompt (p7): 14 runs, 280 shapes.
A run is complete when generation, verification and validation finished for all twenty questions; shape quality plays no role.
Runs with earlier prompts, incomplete runs and further runs are not included. Five further runs of the same models with the final
prompt exist (100 shapes); 75 of these shapes agree with the expected result.

## Reading `shape_table.csv`

`compared_with_expected` compares the nodes flagged by the shape with the nodes that really violate the question:

| Value | Meaning |
|---|---|
| `agrees` | Exactly the expected nodes are flagged. |
| `misses` | Some violating nodes are not flagged. |
| `over-flags` | Some correct nodes are flagged. |
| `misses and over-flags` | Both. |
| `vacuous` | The shape has no focus node, so it checks nothing. |
| `not evaluated` | The shape could not be run; see `not_evaluated_reason`. |

- `stage`: `raw` is the first answer of the model, `repaired` is the version after the verifier.
- `prefixes_added_before_run`: `yes` if missing or misplaced prefix declarations were completed before the run. The shape
  is logged and checked as the model wrote it, so it fails the static Turtle check but can still be run.
- `flagged_ids_file`: the list of the flagged nodes. Shapes that agree flag exactly the nodes of their question in
  `violating_nodes.csv`. Empty if the shape flags nothing.
- `flagged_tool_way`: the number of flagged nodes as the authoring tool counts it. The tool also counts nodes that a SPARQL
  constraint returns although they are not focus nodes of the shape.
- `verifier_tests_passed`, `verifier_tests_total`, `verifier_back_translation`: they describe the last version that the verifier
  checked. After a repair attempt this is the changed shape, not the raw one.
- Only repairs that the verifier accepted are stored.
- `not recorded`: the value was not stored.

## Engine

pySHACL 0.31.0 with rdflib 7.3.0 and Python 3.10, no inference except the closure of `rdfs:subClassOf`. A SPARQL
constraint that runs longer than 600 seconds is stopped.

## Limits

- The reference queries and the planted test data were written by a language model (Claude).
- `paper_tables.py` runs from this folder alone:
  `python scripts/paper_tables.py --table shape_table.csv --planted planted_violations/planted_results.csv --out <new folder>`.
- `paper_extra.py` also runs from this folder alone (it needs rdflib and pySHACL):
  `python scripts/paper_extra.py --table shape_table.csv --planted planted_violations/planted_results.csv --mutants mutants --shapes shapes --out <new folder>`.
- The other scripts show how the results were made. They import modules of the authoring tool and read its log database and the
  graph database, which are not included, so they do not run from this folder alone.
- The prompt is rebuilt with the code of the tool. The order of the ontology terms in it can differ from the original calls.
- The instance graph is not included. With it, `replay_on_graph.py` runs all released shapes again from this folder alone:
  `python scripts/replay_on_graph.py --graph instance_graph.nt.gz --folder .`.
