# Can this evaluator judge this task?

A [frozen profile](profiles.md) records how a judge performed during calibration. A registry records how that exact judge performs against fresh, blind human judgments for a particular project, task and language. Create one private directory per scope. A judge validated for English support replies starts **Experimental** on a different project or language.

## Choose the policy before collecting evidence

Use the exact evaluator name and settings from calibration. This example assumes a frozen [agent profile](executions.md) named `behavior` with the criterion `respects_request`.

```sh
R=.private/support-en
autorefine registry init --registry "$R" --profile behavior --evaluator "$EVALUATOR" \
  --project support --task reply --language en \
  --min-per-class 10 --min-agreement 0.8 --min-lower-bound 0.6
autorefine registry status --registry "$R"
```

The numbers above are configurable defaults. Choose them for the consequences of mistakes. Every judge criterion needs at least ten scored human PASS examples and ten scored human FAIL examples by default. For each class separately, at least 80% must agree and the lower end of the 95% Wilson interval must reach 60%. For example, 9/10 has a lower bound around 59.6%, so it misses this policy even though the point estimate is 90%. Ten out of ten clears both thresholds. These estimates describe the sample. Related cases can overstate precision.

## Validate on independent cases

Choose representative cases **before** examining evaluator decisions. Include difficult failures. Use one real execution per input and context. Keep calibration, benchmark, previous audit and agent comparison cases separate. Reserve paraphrases and related scenarios together by hand. The CLI checks normalized input and context even across changed IDs, rounds, variants and outputs. For prose it checks normalized document text even with different facts.

```sh
autorefine export --input validation.jsonl --run-dir .private/sample
autorefine label --profile behavior --dimension respects_request \
  --input .private/sample/manifest.jsonl --output .private/human.jsonl --source real
autorefine check --profile behavior --evaluator "$EVALUATOR" \
  --input .private/sample/manifest.jsonl --run-dir .private/check
```

Have a person label all examples before seeing any evaluator verdicts. Repeat `label` for every judge criterion using the same output file. For a document profile, start with a [document manifest](profiles.md) and skip `export`. Use `--source synthetic` for invented inputs, even when a human labels them. Such examples can help diagnose mistakes but cannot validate a scope.

Send each prompt in `.private/check/requests.jsonl` separately to the declared evaluator. Save its responses in [the review format](profiles.md#test-the-evaluator) in `.private/check/responses.jsonl`. Run these commands individually.

```sh
autorefine report --run-dir .private/check --evaluator "$EVALUATOR"
autorefine audit --run-dir .private/check --evaluator "$EVALUATOR" --labels .private/human.jsonl
autorefine registry validate --registry "$R" --run-dir .private/check --labels .private/human.jsonl
autorefine registry status --registry "$R" --json
```

A `report` exit of 1 is expected when some examples fail. An `audit` exit of 1 signals disagreements or exclusions. Continue with those completed reports, including adverse results. The registry checks responses, reports, audit files, labels and the frozen profile on every read. Keep them in place. Invalid or reused evidence exits 2.

| State | Meaning |
| --- | --- |
| Experimental | No successful explicit validation yet. |
| Validated for scope | A fresh validation met every threshold. Subsequent recorded audits still meet them. |
| Needs revalidation | A previously validated evaluator failed a later audit or validation. |

Every batch stands alone. No pooling can hide recent deterioration. Incomplete labeling, synthetic inputs or any abstention block acceptance. Abstentions are counted separately and excluded from class rates. A missing class has no rate. Inspect false passes (human FAIL, judge PASS) and false alarms (human PASS, judge FAIL) in the audit. The JSON history includes counts, intervals, evidence fingerprints, pairs and reasons.

Repeat the sampling, labeling, check, report and audit steps on fresh material as usage changes. Record that new batch even when results disappoint.

```sh
autorefine registry audit --registry "$R" --run-dir .private/july-check --labels .private/july-human.jsonl
autorefine registry status --registry "$R"
```

Both `registry audit` and `registry validate` exit 1 when the resulting state is unvalidated. Only `registry validate` can grant or restore validation. Use another fresh batch for that decision. A changed policy, prompt, model, criterion or scope requires a new registry and, for evaluator changes, a newly calibrated and frozen profile.

## Require validation for acceptance

From the project root, pin the registry and scope once. Use a separate review for the executions being compared.

```sh
autorefine registry require --registry "$R"
autorefine evaluate --input agents.jsonl --review-dir .private/agent-check \
  --evaluator "$EVALUATOR" --out .private/scores.json
autorefine compare --input .private/scores.json --baseline A --run-dir .private/comparison
```

The CLI looks for the nearest `.autorefine-registry.json` in the working directory or its parents. Scripts running elsewhere can supply `--registry DIR` explicitly to `evaluate`, `compare`, `propose`, `trial` and `recommend`. An explicit choice must match any project pin and earlier receipts. Unconfigured projects can still run exact checks alone.

Missing reviews or insufficient validation leave advisory scores and exit 1. Comparisons cannot pass with these blockers. Proposals and trials carry the requirement forward. Recommendations require the original scope, matching verified reviews and unchanged validation evidence throughout. A changed history invalidates earlier scores even after a passing audit. Score again and start a new experiment with fresh holdouts if applicable. Swapping a pin or editing private evidence causes an error.

Keep the local pin, absolute paths, reports and labels private. Input reservations apply within the same profile directory. Manage separation across copies and different profiles yourself. Local checks detect inconsistent artifacts and accidental history truncation. People remain responsible for declaring scope, language, model identity, blind procedure and real input provenance honestly. Anyone able to rewrite the whole workspace could also rewrite its records.
