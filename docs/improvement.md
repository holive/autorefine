# Test a change to an agent's instructions

Use a recurring development failure to propose one change. Reserve new cases before running either prompt. Autorefine checks paired recordings and leaves the final decision to you. Your runner executes the agent.

## Try it offline

From a checkout with the package installed, run this scripted test. It scores a baseline that interrupts twice, drafts a revision, compares both prompts on fresh cases and checks the recommendation. The recordings are fictional.

```sh
python3 tests/test_improvement.py PromptTrial.test_offline_experiment
```

## Find recurring mistakes

Record [executions](executions.md) with `split` set to `dev` and the lowercase SHA-256 digest of the actual prompt bytes in `prompt_sha256`. Use a separate directory for each trial under a common workspace.

```sh
autorefine evaluate --input development.jsonl --out dev.json
autorefine propose --input dev.json --baseline A --prompt baseline.md --run-dir trials/01
```

Only criteria that fail on at least two distinct input and context pairs qualify. For output kinds, actions, decisions and boolean fields, both cases must expect the same value. Repeating a case never counts twice. Inspect `trials/01/request.json`. It contains the prompt and private development examples. Share it only with an authorized editor. Keep test materials away from the editor.

For repeated output-kind errors the CLI can draft `candidate.md` using fixed suggestions. Review it for fit. Otherwise have an editor produce the complete candidate in that file. Keep the original intact. For Cue, use the exported prompt bundle for the baseline. Keep the JSON format in `candidate.md` and edit only the instructions inside `normal` and `held`.

## Freeze a trial

Prepare a private `heldout.jsonl` outside the editor's workspace. Each line contains only the case ID, input, optional context and expected fields. Here are two example cases.

```jsonl
{"case_id":"t1","input":"Give me a moment to read.","expected":{"kind":"silence"}}
{"case_id":"t2","input":"What should I try next?","expected":{"kind":"text"}}
```

```sh
autorefine trial --run-dir trials/01 --candidate B --holdout heldout.jsonl --rounds 2
```

Optional thresholds include `--min-pass-rate` (0–1), `--max-latency-ms`, `--max-tokens` and `--max-cost-usd`. Maximums apply to candidate means and require complete measurements. The trial fixes these thresholds before releasing the runner inputs.

Keep the sibling directories and their shared `.autorefine-holdouts` file together. The ledger tracks development inputs and reserves each normalized test input and context pair, even if a trial is abandoned. Independent workspaces cannot detect each other's reuse. Separate related conversations manually to prevent leakage through similar cases.

## Run and compare

Run both frozen prompts from the trial directory in fresh sessions using `inputs.jsonl`. Give each agent only its input and context. Keep models and other settings constant. Use the printed prompt hashes, variant names A and B, rounds 1 and 2, and `split` set to `test`. After inference join each output to the original case by ID, including the expected fields, and save `recordings.jsonl`. If you used a calibrated profile in development, use the same profile and a new verified review of these recordings when scoring.

```sh
autorefine evaluate --input recordings.jsonl --out test.json
autorefine recommend --run-dir trials/01 --input test.json
```

Read `recommendation.json` for the paired results and reasons. A complete trial can recommend human review only if a newly passing case-round fixes a targeted failure, no criterion regresses, and all gates pass. For example, if the agent repeatedly spoke when silence was expected, the candidate must fix that mistake on a fresh case. Answering a previously ignored question cannot satisfy that requirement. Errors and missing evidence block a recommendation. Exit codes are 0 for `REVIEW_FOR_ADOPTION`, 1 for `KEEP_BASELINE` and 2 for invalid evidence.

An identical retry is safe. Changing prompts or repeating the experiment requires fresh test cases. Recorded hashes check file consistency. The runner remains responsible for honest prompt attribution, complete logs and independent sessions. A gain on a small sample is a reason to inspect the change, without establishing a general improvement.
