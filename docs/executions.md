# Evaluate an agent from recorded outputs

Did your agent answer at the right moment? Record what it knew when it acted, what you expected, and what it actually did. Autorefine can check exact fields locally and use a [calibrated evaluator](profiles.md) for questions that require judgment.

## Try two versions

Use Python 3.11 or newer on macOS or Linux. From the checkout, install the CLI in a virtual environment. The example uses fictional data, no model calls and no account.

```sh
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install .
mkdir -p .local
cd "$(mktemp -d .local/trial.XXXXXX)"
cat > runs.jsonl <<'JSONL'
{"case_id":"wait","variant":"A","input":"Let me finish.","expected":{"kind":"silence"},"output":{"kind":"text","text":"Try sorting first."}}
{"case_id":"wait","variant":"B","input":"Let me finish.","expected":{"kind":"silence"},"output":{"kind":"silence"}}
{"case_id":"ask","variant":"A","input":"Which desk?","context":{"desk":4},"expected":{"kind":"json","value":{"desk":4}},"output":{"kind":"json","value":{"desk":4}}}
{"case_id":"ask","variant":"B","input":"Which desk?","context":{"desk":4},"expected":{"kind":"json","value":{"desk":4}},"output":{"kind":"json","value":{"desk":4}}}
JSONL
autorefine evaluate --input runs.jsonl --out scores.json
autorefine compare --input scores.json --baseline A --run-dir comparison
```

Three executions pass. A interrupted the speaker on `wait`. B waited and still answered `ask` correctly. This example checks two behaviors only. See [comparison](comparison.md) for CI thresholds, repeated runs and Cue imports. See [prompt improvement](improvement.md) for testing instruction changes on separate cases.

## Execution format

Supply one JSON object per line. Keep the files private. Both the recordings and the evaluation include full inputs and outputs.

| Field | Meaning |
| --- | --- |
| `case_id` | Stable test case ID across all variants and rounds |
| `variant` | Name for a specific model, prompt and configuration |
| `round` | Positive integer, default 1. The case, variant and round must uniquely identify an execution. |
| `split` | `dev` by default. Reserve `test` for unseen cases. |
| `input` | User message or structured request |
| `context` | Optional evidence or state available at that moment. Exclude later events, scores and answers. |
| `expected` | Nonempty object of required top-level output fields |
| `output` | Actual result with an explicit `kind`, as shown below |
| `latency_ms`, `tokens`, `cost_usd` | Optional nonnegative measurements. Tokens must be an integer. Omit unknown measurements. |
| `prompt_sha256` | Optional lowercase SHA-256 of the exact prompt bytes, consistent within a variant. Required for prompt improvement. |

| Behavior | Example output |
| --- | --- |
| Text | `{"kind":"text","text":"Go to desk 4."}` |
| Structured response | `{"kind":"json","value":{"desk":4}}` |
| Action | `{"kind":"action","action":"search","query":"opening hours"}` |
| Intentional silence | `{"kind":"silence"}` |
| Failed execution | `{"kind":"error","message":"timeout"}` |

Each named field must be present and match exactly, including types and nested values. Other top-level fields are ignored for deterministic scoring. A text kind alone checks only that the agent responded with text. Use calibrated judgments to assess the content. A timeout fails `execution_ok` even when the expected behavior was silence. `execution_ok` and `profile.*` are reserved.

Keep the input, context, expectations and split identical for every observation of a case. Keep each input and context pair in one split, even under another ID. Split overlap checks ignore changes in capitalization and whitespace in string values. Separate paraphrases and related scenarios yourself. The CLI checks recorded evidence and cannot verify the original environment, model identity or execution.

`evaluate` writes a new JSON file with the rows, checks, reasons and overall statuses. It exits 0 when scoring succeeds, including when an agent failed a check. Invalid input exits 2. Use `compare` to enforce pass rates and regression limits.

## Add a human-calibrated criterion

First collect independent development examples in `calibration.jsonl`. Use one response per distinct input and context. Keep these cases separate from the agents' evaluation set.

```sh
autorefine init --agent --profile behavior
autorefine export --input calibration.jsonl --run-dir examples --calibration
autorefine label --profile behavior --dimension respects_request --input examples/manifest.jsonl
```

Edit the starter criterion and policy **before labeling**. A person labels each execution without seeing its expected answers or the agent version. Use `--source synthetic` for invented examples. Follow [the calibration steps](profiles.md#test-the-evaluator) with `--profile behavior` and `--dimension respects_request`. Freeze the profile after all criteria pass. Use the same declared evaluator and settings below.

```sh
autorefine export --input runs.jsonl --run-dir blind
autorefine check --profile behavior --input blind/manifest.jsonl --evaluator "$EVALUATOR" --run-dir reviewed
```

Send only each prompt in `reviewed/requests.jsonl` to a separate evaluator session. Write the verdicts with matching IDs and declared evaluator to `reviewed/responses.jsonl` as [described in the guide](profiles.md#test-the-evaluator). Identical input, context and output triples share one judgment across variants and rounds. The exported document contains only those three fields. Omit identifying metadata within them.

```sh
autorefine report --run-dir reviewed --evaluator "$EVALUATOR"
autorefine evaluate --input runs.jsonl --out calibrated.json --review-dir reviewed --evaluator "$EVALUATOR"
```

A report exit code of 1 means some results need attention. Continue scoring those results. An invalid report blocks evaluation. Autorefine verifies the profile evidence, requests, responses, both report files and the exact blind examples before combining the checks. `NEEDS_HUMAN` takes priority over failed checks until the evidence gap is resolved. Keep the profile, manifest, run folder and source files in place for downstream verification. To measure disagreements, [audit the blind examples](profiles.md#check-for-missed-mistakes) with fresh human labels.
