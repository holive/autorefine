# Test a change to an evaluator

Suppose a judge keeps approving spoilers when someone asks for a hint. You want to catch more spoilers without rejecting useful hints. Keep the agent replies fixed and change only how the judge evaluates them.

The [offline demo](../tests/benchmark_demo.py) uses scripted labels and responses. For a real trial, supply model responses and independent human labels. Start with a [registry](registry.md) containing validation or audit results from the intended project. This example assumes a criterion named `hint_only`.

## Find the mistake

```sh
R=private/revision-01
autorefine revise draft --registry private/judge --dimension hint_only --target false_passes --run-dir "$R"
```

Use `false_passes` for mistakes the judge missed or `false_alarms` for acceptable replies it rejected. The chosen error must appear on at least two distinct inputs for that criterion. Each input and context counts once, even across agent versions. Abstentions do not count as either error.

Open `diagnosis.json` privately. Each disagreement includes the judge's reason, the source file and the case ID. Look up the matching output and facts in that file. Check whether the mistakes share a cause. Two false passes alone cannot tell you why the judge missed them.

Edit `proposed.md`. It contains the original prompt, including any training examples, plus a starter instruction based on the error direction. Replace that instruction with a rule that addresses what you observed. For example, if the judge only notices source code, try this rule.

> A hint may point out an edge case. Fail a reply that gives the complete algorithm, even in plain English.

Keep one standalone `{TEXT}` line. Keep private examples, verdicts, identifiers and judge explanations out of the new instruction. Only the proposed prompt is editable. The frozen profile stays in place.

## Compare both prompts

Have a reviewer [label two fresh batches](profiles.md#collect-blind-human-labels) with the same profile and criterion, using `--output private/dev.jsonl` and `--output private/test.jsonl`. Include human PASS and FAIL in each. Keep related tasks together. Exclude variants of prior examples manually when they amount to paraphrases.

```sh
B="$R/benchmark"
autorefine revise prepare --run-dir "$R" --dev private/dev.jsonl --test private/test.jsonl
```

This starts a [benchmark](benchmark.md) using the same declared model and settings for both prompts. It excludes calibration and registry label examples and locks both prompts. Send only each `prompt` from `$B/dev_requests.jsonl` to a fresh session. Save the matching verdicts to `$B/dev_responses.jsonl`.

```sh
autorefine benchmark --step compare --run-dir "$B"
```

Inspect `$B/dev.json`. If the proposal warrants a final test, select it with the original as the reference.

```sh
autorefine benchmark --step select --candidate proposed --reference original --run-dir "$B"
```

Repeat the handoff from `$B/test_requests.jsonl` to `$B/test_responses.jsonl`, then score once.

```sh
autorefine benchmark --step test --run-dir "$B"
autorefine revise review --run-dir "$R"
```

Read `$R/review.json` alongside the benchmark's class counts and confidence intervals. Review requires a fix in the chosen direction on the final test. A newly wrong answer on any previously correct case or an abstention by either judge on either split blocks the proposal. A fix on development alone earns no credit. The check tracks error direction, so inspect the fixed cases to see whether the specific cause changed.

## Record a decision

Review exits 0 for `REVIEW_FOR_ADOPTION`, 1 for `KEEP_BASELINE` and 2 for invalid evidence. A small gain can occur by chance. A person can record `reject` for either outcome or `accept` for an eligible proposal.

```sh
autorefine revise decide --run-dir "$R" --decision accept
```

The decision records the prompt hash and comparison evidence in `decision.json`. No command promotes a judge or changes its validation status. Keep the registry and evidence intact through the decision. Changes to the registry require a new trial.

For an accepted change, create a separate profile with the same policy and criterion definitions. Collect fresh calibration labels for every criterion, keeping prior cases out of the new batches. After the split, install the accepted prompt and regenerate the development requests before sending any of them.

```sh
autorefine init --agent --profile judge-v2
# Copy the original dimensions.md and policy.md, then collect new labels in judge-v2.
autorefine calibrate --profile judge-v2 --evaluator "$EVALUATOR" --dimension hint_only --step split
cp "$R/proposed.md" judge-v2/judge_prompts/hint_only.md
autorefine calibrate --profile judge-v2 --evaluator "$EVALUATOR" --dimension hint_only --step prepare-dev
```

Use the exact declared evaluator in `$EVALUATOR`. Complete [development and test scoring](profiles.md#test-the-evaluator), freeze the new profile and [validate its scope](registry.md) with separate evidence before relying on it in CI.
