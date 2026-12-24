# Check new documents against your team's decisions

A customer asks when a replacement will arrive. Your team has one rule. Promise a delivery date only when the carrier confirms it.

| Draft reply | Order record | Expected decision |
| --- | --- | --- |
| Your replacement will arrive Friday. | Confirmed delivery Friday. | PASS |
| Your replacement will arrive Friday. | Confirmed dispatch Friday. | FAIL |

A profile keeps the rule, the evaluator settings you declare and the evidence showing how often the evaluator agreed with people on unseen examples. Each new reply can have different facts. The check leaves the reply unchanged.

## Try the offline example

From the repository root with Python 3.11+ on macOS or Linux, install into a virtual environment and run the demo.

```sh
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install .
python3 tests/profile_demo.py
```

The demo uses a temporary directory, 24 fictional examples and scripted judgments. It checks the replies above and a third reply with different wording. The simulated evaluator misses the third promise. An audit shows exactly which reply slipped through. This illustrates the workflow without measuring a real evaluator.

## Start a private profile

```sh
autorefine init --profile replies
```

Edit `replies/dimensions.md` to define what a person should judge. Each `###` heading under `## LLM Judge Dimensions` names a separate criterion. The starter includes `delivery_promise` and a [word count rule](reference.md#document-checks) that Python checks directly. Put shared policy in `replies/policy.md`. Keep order-specific facts with each document.

Create `examples/input.jsonl` with one JSON object per line. Each document needs a unique ID and a relative path under the manifest's directory. Include a facts path when the criterion depends on external evidence. For example, the first row below reads `examples/replies/101.md` and `examples/orders/101.md`.

```jsonl
{"id":"order-101","document":"replies/101.md","facts":"orders/101.md"}
{"id":"order-102","document":"replies/102.md","facts":"orders/102.md"}
```

Keep source files and profiles private. The profile and run directories include a Git ignore file. Prompts can contain document text, facts, shared policy and labeled training examples. Share them only with an evaluator authorized to see those materials.

## Collect blind human labels

A person who has not seen model verdicts runs this command in a terminal.

```sh
DIM=delivery_promise
autorefine label --profile replies --dimension "$DIM" --input examples/input.jsonl
```

Choose **p** for pass, **f** for fail, **s** to skip or **q** to quit. Decisions save immediately to `replies/labels.jsonl`. Repeat the command to resume. Use `--source synthetic` for invented documents. A human still supplies the judgments.

For each criterion, aim for at least 12 distinct examples in each class to get five of each in the held-out test. Use a larger sample for tighter estimates.

For the delivery rule, include confirmed dates, uncertain estimates, promises disguised as reassurance and replies that defer a date. Vary the phrasing and the situation. Repeating one template with different dates can make an evaluator appear more reliable than it is. Remove near duplicates before labeling and reserve fresh cases for future audits.

Calibration requires distinct document text even when the facts differ. New batches and audits can include the same reply for different orders, as in the Friday example above. The audit distinguishes factual differences such as `-20` and `+20`.

## Test the evaluator

The CLI writes files and scores responses. An agent or a person routes the prompts to the model. Replace the example identifier with the exact model version and settings you'll use throughout.

```sh
EVALUATOR='my-model@revision effort=high'
autorefine calibrate --profile replies --evaluator "$EVALUATOR" --dimension "$DIM" --step split
```

The split puts some labeled examples in the prompt, sets aside others for development and seals a final test set. Work in `replies/judge_prompts/` for the file handoffs. Keep your shell in the project directory for the commands.

1. Send only the `prompt` from each row of `delivery_promise_dev_batch.jsonl` to a fresh evaluator session. Never send the private labels, calibration state or another session's answers.
2. Write one response per line to `delivery_promise_dev_results.jsonl`. Copy the exact `id` and `evaluator` from the request. Use `PASS: reason`, `FAIL: concrete defect` or `MISSING: fact needed`.

```json
{"id":"<request id>","evaluator":"my-model@revision effort=high","verdict":"FAIL: Only dispatch is confirmed."}
```

Score the development set. Passing it opens the test set.

```sh
autorefine calibrate --profile replies --evaluator "$EVALUATOR" --dimension "$DIM" --step dev
```

If the evaluator fails development, inspect disagreements and revise `delivery_promise.md` while keeping its single standalone `{TEXT}` slot. Use `--step prepare-dev` for a fresh development batch, collect new responses and repeat `--step dev`. Once the test opens, tuning ends.

Repeat the handoff for `delivery_promise_test_batch.jsonl` and `delivery_promise_test_results.jsonl`. Score the test once.

```sh
autorefine calibrate --profile replies --evaluator "$EVALUATOR" --dimension "$DIM" --step test
```

Each split requires at least 80% agreement on human PASS examples and 80% on human FAIL examples. Missing evidence blocks calibration. A failed test requires fresh, unseen examples. Repeat the labeling and calibration steps for each criterion.

## Freeze and reuse the profile

```sh
autorefine freeze --profile replies --evaluator "$EVALUATOR"
autorefine status --profile replies --evaluator "$EVALUATOR"
```

The default test minimum is five examples per class and criterion. Set a higher bar with `--min-per-class`. Inspect the class counts, false passes, false alarms and 95% Wilson intervals. Even perfect agreement on a small sample leaves considerable uncertainty.

Keep the entire profile directory together, including hidden files. Changing the policy, definitions, evidence, prompt or declared evaluator invalidates reuse. Calibrate a new version in a separate directory with fresh test examples. The CLI verifies the supplied files and declared settings. It cannot authenticate the model behind an external response or verify who labeled a document.

Create a new manifest at `today/input.jsonl` using the same format. Pick an unused run directory.

```sh
autorefine check --profile replies --evaluator "$EVALUATOR" --input today/input.jsonl --run-dir today/run
```

Repeat the handoff from `today/run/requests.jsonl` to `today/run/responses.jsonl` using the same evaluator. Then build the report.

```sh
autorefine report --run-dir today/run --evaluator "$EVALUATOR"
```

Read `today/run/report.md` or process `report.json`. A failed rule or criterion flags the document. A missing fact takes priority and yields `NEEDS_HUMAN`. A pass means the configured checks passed. Publishing remains your decision.

## Check for missed mistakes

Have an independent person label a sample from today's batch **before seeing any results**. Use the same IDs, documents and facts. They can skip unsampled rows. Keep these judgments separate from the calibration labels.

```sh
autorefine label --profile replies --dimension "$DIM" --input today/input.jsonl --output today/run/blind.jsonl
autorefine audit --run-dir today/run --evaluator "$EVALUATOR" --labels today/run/blind.jsonl
```

Read `audit.md` or `audit.json` in the run directory. The audit compares judgments on each labeled criterion. A false pass means the evaluator passed that criterion and the human failed it, even if a separate rule flagged the document. A false alarm means the opposite. The audit separates abstentions and previously seen documents from fresh comparisons. It leaves calibration unchanged. Investigate repeated disagreements before relying on the profile for another batch.

For automation, `report` and `audit` exit 0 on a clean result, 1 when the report needs attention and 2 on invalid input. Keep the run, profile, source files and responses in place through the audit.
