# NL2SHACL evaluation scripts

In the portal, language models translate 20 natural-language questions about a CMP knowledge graph into SHACL shapes.
These scripts export the logged runs and check whether each shape flags the correct nodes.

They call no language model, and they only read MongoDB and GraphDB. Results go to the folder given with `--out`.

## Files

| File | Purpose | Output |
|---|---|---|
| `questions.py` | The 20 questions, the expected result of each (1–13 pass, 14–20 fail) and one SPARQL reference query per question. Imported by the other scripts. | – |
| `check_expected_results.py` | Runs the reference queries on GraphDB to find the nodes that really violate each rule. | `expected_results.csv`, `violating_nodes.csv` |
| `run_shapes_on_graph.py` | Runs every generated shape on a local copy of the graph with pySHACL. | `graph_runs.jsonl`, `flagged_nodes/` |
| `build_shape_table.py` | Joins the logs, the reference results, the graph results and the portal's PDF reports. | `shape_table.csv`, `run_table.csv` |
| `run_shapes_on_planted.py` | Runs the shapes of questions 1–13 on small graphs with one planted violation each, to separate shapes that work from shapes that do nothing. | `planted_results.csv` |
| `paper_tables.py` | Makes the result tables of the paper (per model, per check, per question) and the other numbers in its text. | `table_1.csv`, `table_2.csv`, `table_3.csv`, `numbers.txt` |
| `check_used_properties.py` | Finds the properties in each shape that never occur in the graph. Such a shape can reach nodes and still never fire. | `unused_properties.csv` |
| `run_mutants.py` | Makes many small faults by rule in the graphs of questions 1–13 and runs the shapes on them, to check that the one planted fault was not a lucky choice. | `mutants.csv`, `mutant_results.csv`, `mutant_nodes.csv` |
| `check_execution.py` | Compares two ways to run the embedded queries: once over the whole graph (as here and in the portal) and once per focus node (standard). | `execution_check.csv` |
| `check_execution_graph.py` | The same comparison on the real graph, for up to 100 flagged and 100 other nodes per shape. | `execution_check_graph.csv` |
| `paper_extra.py` | Further numbers of the paper: node-level scores, causes of failure, agreement between shapes, the second reading of question 19, mutants. | `numbers_extra.txt`, `baselines.csv` |
| `make_anonymous_copy.py` | Makes the copy for the anonymous repository: study runs only, neutral namespace, no names. Its README is `anonymous_README.md`. | a new folder |
| `export_instance_graph.py` | Writes the instance graph with the neutral namespace into one file. Nothing is uploaded. | a new `.nt.gz` file |
| `replay_on_graph.py` | Runs the released shapes on that file again and compares the result. Needs only the anonymous copy and the graph file. | text on the screen |
| `export_mongodb.py` | Exports the generated shapes and the timing log, without e-mail addresses. | `runs.csv`, `shapes.csv/.json`, `timing_log.csv/.json` |

## How to run

Run from the repository root with the Python environment of the backend. `backend/.env` must contain the MongoDB and
GraphDB settings. `build_shape_table.py` also needs the `pdftotext` command and the PDF reports in `validation_reports/`.

```
python NL2SHACL_script/check_expected_results.py --out <folder>
python NL2SHACL_script/run_shapes_on_graph.py --out <folder>
python NL2SHACL_script/build_shape_table.py --out <folder>
```

Use the same `<folder>` for all three steps, and a new one for a new evaluation. Step 2 can take several hours. It saves
after every shape and continues where it stopped when it is started again.

The planted violations are in `planted_violations_2026-12-16/`, with their own README. The run needs `shape_table.csv` and
takes about a minute:

```
python NL2SHACL_script/run_shapes_on_planted.py --planted <planted folder> --table <folder>/shape_table.csv
```

The mutants start from the same graphs. The run takes about six minutes and needs a new folder:

```
python NL2SHACL_script/run_mutants.py --planted <planted folder> --table <folder>/shape_table.csv --out <mutants folder>
```

The tables of the paper need these results:

```
python NL2SHACL_script/paper_tables.py --table <folder>/shape_table.csv --planted <planted folder>/planted_results.csv --out <folder>
python NL2SHACL_script/check_used_properties.py --table <folder>/shape_table.csv --planted <planted folder>/planted_results.csv --out <folder>
```

`paper_extra.py` also needs the comparison of the two ways to run a query (about five minutes):

```
python NL2SHACL_script/check_execution.py --planted <planted folder> --table <folder>/shape_table.csv --out <folder>
```

and the same on the real graph (about an hour; it can be stopped and started again):

```
python NL2SHACL_script/check_execution_graph.py --table <folder> --graph-cache <file> --out <folder>
```

It reads one Turtle file per shape. `make_anonymous_copy.py` writes them, so use the `shapes` folder of an earlier copy:

```
python NL2SHACL_script/paper_extra.py --table <folder>/shape_table.csv --planted <planted folder>/planted_results.csv --mutants <mutants folder> --shapes <anonymous copy>/shapes --out <folder>
```

The copy for the anonymous repository is made from these results. The script stops with an error if a file still contains a
name, the university or the project:

```
python NL2SHACL_script/make_anonymous_copy.py --table <folder> --planted <planted folder> --mutants <mutants folder> --out <new folder>
```

The log export is independent of these steps and needs its own new folder:

```
python NL2SHACL_script/export_mongodb.py --out <new folder>                        # complete runs only
python NL2SHACL_script/export_mongodb.py --out <new folder> --prompt-version p7    # complete runs with prompt p7
python NL2SHACL_script/export_mongodb.py --out <new folder> --all                  # everything in the logs
```

A run is **complete** when it has one shape for each of the 20 questions and when generation, verification and validation
all finished. Shape quality plays no role.

## Reading the results

`shape_table.csv` is the main result, with one row per shape. The column `compared_with_expected` compares the nodes
flagged by the shape with the nodes that really violate the rule:

| Value | Meaning |
|---|---|
| `agrees` | Exactly the expected nodes are flagged. |
| `misses` | Some violating nodes are not flagged. |
| `over-flags` | Some correct nodes are flagged. |
| `misses and over-flags` | Both. |
| `vacuous` | The shape has no focus node, so it checks nothing. |
| `not evaluated` | The shape could not be run; see `not_evaluated_reason`. |
| `pending` | The shape has not been run on the graph yet. |

Other important columns:

- `stage`: `raw` is the first answer of the model, `repaired` is the version after the AI check. Use `raw` to compare models.
- `run_complete`: `yes` or `no`, as defined above. Runs that are not complete stay in the table.
- `prompt_version`: runs with different prompt versions are not repeats of each other.
- `repeat_number`: counts all runs per model and prompt version, including runs that are not complete.
- `flagged_ids_file`: the file with the IDs of the flagged nodes.

## Limitations

- The portal does not store the verifier details (blind tests, back-translation) of each shape. They are read from the PDF
  reports, which print them for only some of the rules. Missing values are marked `not recorded`. They describe the last version
  that the verifier checked. After a repair attempt that is not the raw shape, so do not compare them with the raw result.
- The log holds only the repairs that the verifier accepted. Rejected attempts are not stored.
- The graph run follows the validation of the portal, with one difference: a node returned by a SPARQL constraint counts as
  flagged only if it is a focus node of the shape. `flagged_portal_way` gives the number as the portal counts it.
- A SPARQL constraint that runs longer than 600 seconds is stopped, and the shape is marked `not evaluated`.
