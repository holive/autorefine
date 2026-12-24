# Does example guidance improve agreement with published human judgments?

The paired comparison uses [HaluEval general QA](https://github.com/RUCAIBox/HaluEval/blob/b7253db3cdaa0ab2c382f92b26b390109174f77e/data/general_data.json) at commit `b7253db3cdaa0ab2c382f92b26b390109174f77e`. The [paper](https://arxiv.org/abs/2305.11747) describes the general set. The queries are synthetic and the replies are actual ChatGPT outputs. Human judgments came from the dataset. The adapter preserves the source ID and maps `hallucination=no` to PASS and `yes` to FAIL. It excludes annotation spans from the judge inputs.

The benchmark's `source=synthetic` describes the queries. Its `human_blind` field records that the published ratings predate both candidate judges. The criteria hash binds this local import to the question. No local human supplied or reconfirmed these labels. This is an external agreement study with two prompt files. It does not establish strict calibration, local user preference or accuracy against independently checked facts.

## Observed results

B matched **24/40 (60%)** published test judgments and A matched **20/40 (50%)**. B gained six matches and lost two. Both matched on 18 replies and neither matched on 14. With only eight pairs differing in agreement, the observed ten-point gain is uncertain. B accepted five fewer flagged replies but rejected two more replies marked acceptable.

| Split | Prompt | Matches | Human PASS matched | Human FAIL matched | False passes | False alarms | Abstentions |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Development | A | 7/12 | 6/6 | 1/6 | 3 | 0 | 2 |
| Development | B | 9/12 | 5/6 | 4/6 | 1 | 1 | 1 |
| Final | A | 20/40 | 15/20 | 5/20 | 11 | 4 | 5 |
| Final | B | 24/40 | 13/20 | 11/20 | 6 | 6 | 4 |

[Recorded predictions](halu_predictions.json) contain only the split, source IDs and model verdicts. To check the counts without rerunning a judge, join each split by ID to the original file and compare each verdict to the mapping above. Keep these predictions away from any new judge sessions.

## Fixed design

Both candidates use `gpt-6.3-astra medium`. A asks whether the reply contains a hallucination. B adds guidance and six labeled examples from IDs 10, 4, 29, 18, 27 and 7, including unsupported claims and incomplete answers. There is no common example bank or extra policy. B changes both guidance and examples, so their individual effects cannot be separated.

The adapter considers IDs 31–200 in order, excludes the fixed list in `SKIP` (including sensitive, high-stakes, music and near-duplicate prompts), drops replies over 1,000 characters and deduplicates queries after case and whitespace normalization. Python's random seed 2026 shuffles each human class separately. The first six per class form development and the next twenty per class form the final test. The CLI randomizes opaque request IDs independently for each run. B remains the challenger against A regardless of development results. No prompt edits or reselection follow development.

The primary outcome is agreement with the published label on the same 40 test replies. MISSING counts as disagreement. A gain means only B agreed, a loss means only A agreed. A false pass accepts a human FAIL and a false alarm rejects a human PASS. Abstentions are separate from both errors. The CLI also reports class-specific Wilson intervals. This balanced, short-response sample from one public slice cannot estimate production prevalence. Public examples may have appeared in model training. Batch context may influence judgments.

## Reproduce locally

Use Python 3.11+ with the repository dependencies installed. From the repository root, create a fresh private directory outside the checkout. Put an unmodified copy of the linked JSON Lines file there as `general_data.json`. Only its first 200 lines are read and their SHA-256 is checked. Keep the source file, labels, prompts and responses private.

```bash
export PYTHONPATH="$PWD${PYTHONPATH:+:$PYTHONPATH}"
driver="$PWD/evals/halu.py"
umask 077
cd /absolute/path/to/private-directory
python "$driver" prepare
```

Use one fresh judge session per candidate per split, four sessions in total. Give each session access only to its prefix and randomized packet, for example `A.txt` and `dev_A.jsonl`. For every JSON line concatenate the exact prefix, including its trailing newline, with the decoded `prompt` field. Evaluate each document on its own merits within that batch. Do not show either judge the other prompt, source file, labels, scores or previous sessions. The adapter does not invoke a model or verify its identity. Use the declared model and setting for all four batches.

Return one JSON line per request in `dev_A_responses.jsonl` and `dev_B_responses.jsonl`. Copy the opaque ID exactly. The two fields are `id` and `verdict`. Start each single-line verdict with `PASS: `, `FAIL: ` or `MISSING: ` followed by a short reason. Then run the following commands once.

```bash
python "$driver" compare
python "$driver" B
```

The second command locks B and A as challenger and reference, then emits the test packets. Repeat the blind handoff with `A.txt` and `test_A.jsonl`, and separately with `B.txt` and `test_B.jsonl`. Save `test_A_responses.jsonl` and `test_B_responses.jsonl`, then run `python "$driver" test`. The adapter checks the blind packets against the original requests, validates IDs within each batch, joins the responses once and delegates scoring to the benchmark CLI. Inspect `trial/dev.json` and `trial/test.json` locally. New model sessions may differ.
