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
| `export_mongodb.py` | Exports the generated shapes and the timing log, without e-mail addresses. | `runs.csv`, `shapes.csv/.json`, `timing_log.csv/.json` |
| `export_generations.py` | Earlier export with filters by date, model and tag. Use it with `--no-email`. | `generations_*`, `summary_*` |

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
  reports, which print them for only some of the rules. Missing values are marked `not recorded`.
- The graph run follows the validation of the portal, with one difference: a node returned by a SPARQL constraint counts as
  flagged only if it is a focus node of the shape. `flagged_portal_way` gives the number as the portal counts it.
- A SPARQL constraint that runs longer than 600 seconds is stopped, and the shape is marked `not evaluated`.
