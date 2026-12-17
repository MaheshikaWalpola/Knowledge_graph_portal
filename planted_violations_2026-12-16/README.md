# Planted violations

Small test data for the 13 validation questions that the real graph satisfies.
On the real graph, a shape that works and a shape that does nothing give the same
result. Each file here holds correct data and one planted violation, so the two
can be told apart.

## Files

- `q01.ttl` to `q13.ttl`: one instance graph per question. They hold instances only.
  Merge them with the ontology before running a shape.
- `manifest.csv`: the expected result for each node.
- `planted_results.csv`: one row per shape (first two complete p7 runs per model, 182 generated and 42 repaired shapes),
  written by `NL2SHACL_script/run_shapes_on_planted.py` after the test data was finished.

Roles in the manifest:

| Role | Meaning |
|---|---|
| `violating` | The node that a checker should report. |
| `violating_alternative` | Several nodes are part of the same fault. Reporting any one of them is right. |
| `correct` | Healthy node that the question is about. It must not be reported. |
| `context` | Other nodes in the file, needed for the links. |

## How the files were written

- The data was written by a language model (Claude). It has **not yet been checked by a person**.
- It was written from the question text, the ontology and the structure of the real graph.
  No generated shape, reference query or earlier result was used.
- The nodes have the same properties, datatypes and name patterns as in the real graph. The wafer IDs
  are invented (they start with `9901`) and are not in the real graph.
- Each file was first built with healthy data. Then exactly one triple was changed or removed.
  The comment at the top of each file names this triple.
- Node names were not changed with the fault. For example, the step with the wrong label C is
  still called `step_B_...`.
- A script checked that each file parses, that the datatypes match the real graph (except the
  fault in question 3), and that each file breaks only its own question.

## Planted faults

| Question | Planted fault | Nodes that may be reported |
|---|---|---|
| 1. Exactly one `sosa:observedProperty` | An observation has no observed property | the observation |
| 2. Observed property is a declared `cmpo:CMPParameter` subclass | An observation observes `cmpo:MotorCurrent`, which is not in the ontology | the observation or the property |
| 3. Result typed as `xsd:float` | A result is `"43.2"^^xsd:string` | the observation |
| 4. `sosa:resultTime` follows the order of `cmpo:rawTimestamp` | The fourth of five pressure observations in a step has a result time about 5 s before the third. Its raw timestamp is 10 s after the third | the third or fourth observation, or the step |
| 5. Wafer of the observation is the input wafer of its step | An observation points to the wafer of another step | the observation or its step |
| 6. Stage label is A or B | A step has the label `"C"` | the step |
| 7. Wafer ID is unique | Two wafers have the same ID | either wafer |
| 8. `machineDataId` equals the chamber number | An observation on chamber 5 has `machineDataId` 6 | the observation |
| 9. Average removal rate within 50–170 nm/min | A value of 320.5 | the observation |
| 10. No usage counter decreases within a step | The backing film usage goes 3137.5, 3140.0, 3142.5, 3117.5 | any of these four observations, or the step |
| 11. `DressingWaterStatus` is 0 or 1 | A value of 2.0 | the observation |
| 12. Slurry pH within 0–14 | A value of 17.5 | the observation |
| 13. Zeta potential below −30 mV | A value of −12.5 | the observation |

## Readings that were chosen

Each file tests one kind of violation. Other kinds are possible but are not in the data.

- **Question 1:** zero observed properties, not two. A shape that only limits the maximum
  will miss this fault. A shape that only asks for a minimum will find it.
- **Question 2:** the property is not declared at all. The other kind is a declared class that is
  not a `cmpo:CMPParameter` subclass, such as `cmpo:Wafer`.
- **Question 3:** a string. The other kind is another number type, such as `xsd:decimal`.
- **Question 4:** only one pair is in the wrong order. All time stamps that differ are clearly more than one
  second apart. Observations of the same row share one time stamp, as in the real graph.
- **Question 7:** one ID on two wafers. The other kind is a wafer with no ID or with two IDs.
- **Question 8:** the observation is the node to report, because it carries `machineDataId`. A shape
  written from the chamber side would name chamber 5. This node is `context` and has a note.
  Synthetic and removal-rate observations have no `machineDataId` in the real graph, so they are `context`.
- **Question 9:** above the range. The other kind is a value below 50.
- **Question 10:** the last value is lower than all earlier values in the step. So the fault is visible
  when each observation is compared with the next one, with all others, or first with last.
- **Question 11:** a number above 1. The other kind is a value between 0 and 1, such as 0.5.
- **Question 12:** above the range. The other kind is a negative value.
- **Question 13:** a negative value that is too close to zero. The other kind is a positive value.

## Outcomes in planted_results.csv

| Outcome | Meaning |
|---|---|
| `works` | Reports the violating node (or an accepted alternative) and no correct node. |
| `misses` | Does not report the violating node. |
| `over-flags` | Reports the violating node and also correct nodes. |
| `vacuous` | Reaches no node in the file. |
| `not evaluated` | The shape could not be run. |

Reported `context` nodes do not change the outcome; they are counted in `context_flagged`. This concerns one shape:
DeepSeek V4.1 Flash, question 8, also reports two observations without `machineDataId`.
