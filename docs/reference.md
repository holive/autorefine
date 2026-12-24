# Autorefine reference

Start with the [walkthrough](getting-started.md) to set up Python and try a revision. For the full agent workflow, see [SKILL.md](../SKILL.md).

## Document checks

Pass the draft’s path with `--artifact`. The [manual audit](../phase1/1_manual_audit.md) calls this file `artifact_draft.md`. The walkthrough uses `artifact.md`. Either name works.

In [improve.md](../improve.md), list protected headings under `## Hard constraints` as bullets such as `- "## Terms"`. Leave the field empty if nothing is frozen. Put facts in `context.md`. The optional adversarial persona controls the scheduled critique in the [legacy workflow](#legacy-workflow).

Use unique Markdown headings that start with one to six `#` characters followed by a space. Protection includes the heading, whitespace, line endings and nested sections up to the next heading of equal or higher rank, or the end of the file. The parser skips ordinary backtick and tilde code fences. More complex Markdown may need manual review.

In `examples/dimensions.md`, give each check a unique `### snake_case` heading. Use at least one criterion under `## LLM Judge Dimensions` with a matching `judge_prompts/<name>.md` file. Keep other Markdown files out of that directory.

Under `## Cheap Checks`, give each check one `- Rule:` line. The CLI rejects unsupported rules.

| Rule | What Python counts or matches |
| --- | --- |
| `word count >= 50` or `word count <= 300` | Words separated by whitespace, including Markdown syntax |
| `search for "desk"` or `must mention "desk" or "counter"` | A substring, ignoring case |
| `section '## Terms' exists` or `section heading "Terms"` | Exactly one matching heading |
| `count rows in "Terms" >= 3` | Data rows in the first simple pipe table with outer pipes and a separator row |

## Judge calibration

Follow the [calibration steps](../SKILL.md#calibrate-each-judge) for each criterion. Test examples need independent human PASS and FAIL labels collected without showing model suggestions. Keep test material out of prompts, facts and development examples. Send only the individual prompt to each evaluator. Match every reply to its request ID.

Both the development and test sets require sensitivity and specificity of at least 80%. These rates are estimates. Check the class counts and 95% Wilson intervals, especially with small samples. A passing test on excerpts leaves uncertainty about full documents.

Preserve the entire `judge_prompts` directory, including private `.calibration` files. A validation receipt ties each judge to its definition, prompt, context and scoring evidence. Back up the directory before another split, which regenerates the prompt and batches. Use fresh, unseen human labels when migrating an old judge or retesting after opening a test set.

## Resume a run

Run one command at a time from the same project directory. The default run directory is `runs/refine`. For a custom path, pass the same `--run-dir` to `refine`, `advance` and `review`.

```bash
python3 "$RUN" advance --run-dir runs/revision-1
```

Without a reply, `advance` shows the current request again. Finish writing a reply before advancing. If the CLI rejects the format, correct the pending response and retry.

Keep the run directory private. The append-only `log.jsonl` records progress. On resume, the CLI checks the inputs, requests, consumed responses and saved drafts. If a file changed, restore the recorded version or start a fresh run in another directory.

## When editing stops

A run starts with one rewrite. The default limit is two repairs. Use `--max-repairs 0` for a single attempt.

- A changed frozen section stops the run. A failed rule goes straight to the writer for a targeted repair.
- Once the rules pass, each judge must give one verdict with a reason. A changed draft gets fresh checks.
- A writer’s `MISSING: ...` or a judge’s `FAIL: MISSING: ...` or `MISSING: ...` pauses editing for human input. Start a fresh run once the facts are available. Recalibrate if the facts file changes.
- A placeholder blocks the run and identifies its line. A draft may preserve the exact inline example `` `[PLACEHOLDER: ...]` `` up to its original count.
- An unchanged or repeated draft, a stalled repair, a judge regression or an exhausted repair budget stops further edits.
- Passing all checks leads straight to a blind comparison. A tie or loss retains the original. A win sends the candidate to [human review](getting-started.md#make-the-decision).

## Legacy workflow

Use these commands for existing projects that edit the draft in place. **Back up the working files first.** Prefix each command with `python3 "$RUN"` as in the [walkthrough](getting-started.md#setup).

Check `runs/current_iteration.json` before resuming. Only initialize a fresh legacy project with `init --artifact artifact.md --improve improve.md`. This resets state and copies the draft to `runs/best.md` and `runs/approved.md`. These initial copies carry no human approval.

1. Run `score-before --artifact artifact.md --improve improve.md`. Supply `--context context.md` if using verified facts. Add `--force-rejudge` to bypass cached scores. Older manually supplied test rates trigger a warning. Managed judges require current evidence.
2. In `runs/iter_NNN/`, answer `judge_request.jsonl` in `judge_response.jsonl` unless a cached response is already present. Run `score-after --improve improve.md`.
3. Answer `mutation_request.md` in `mutation_response.md` using its delimiters. Run `apply-mutation --artifact artifact.md`. This writes the candidate directly to the working file before judgment. Answer `judge_request_after.jsonl` in `judge_response_after.jsonl` for every dimension.
4. Run `verdict --artifact artifact.md`. Adoption requires changed text, a higher weighted score and no regressions. A discard restores the prior text. Stall messages are advisory.
5. For a scheduled critique, run `adversarial --artifact artifact.md --improve improve.md`, write `adversarial_response.md` and run `adversarial-process`. This queues a snapshot when the best draft differs from the approval copy and the same draft and question have yet to be queued.
6. A person reviews pending snapshots with `review-checkpoints --improve improve.md`. Use `report` for history. Treat scores as diagnostics.

To migrate, finish or set aside the old iteration, choose a known source version and recalibrate. Start `refine` in a fresh run directory. The new run starts without legacy state or scores.

## Verify locally

From the repository root, install the test dependencies in your virtual environment. The assisted labeling test needs `/bin/bash` and `pexpect`. These checks exercise software behavior with scripted responses in temporary projects. See the [pilot](../evals/README.md) for the separate reader evaluation.

```bash
python3 -m pip install '.[test]'
python3 phase1/test_label.py
python3 phase1/test_validate.py
python3 phase2/test_unit.py
python3 phase2/test_flow.py
python3 phase2/test_refine.py
python3 tests/autorefine_audit.py .
```
