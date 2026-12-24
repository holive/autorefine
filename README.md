# Autorefine

Autorefine stages a Markdown rewrite, checks it against a reader's goal and
requests repairs only for specific failures. A fresh reviewer compares the
qualifying candidate with the original under randomized A/B labels. A human
makes the final decision. The recommended workflow never replaces the input.

**Choose the amount of review for the task.** For a short, low-risk document,
start with one direct rewrite and read it yourself. In the [pilot results](evals/README.md),
all tested approaches tied on the short tasks. Use this conditional workflow
when frozen sections, factual risk, several independent criteria or an audit
trail justify the extra work. The pilot provides no evidence of a quality gain
from additional rounds on those tasks.

Python handles files, deterministic checks and decisions. You provide a writer
and independent evaluators through an agent environment or manual handoff.
The scripts make no model calls. See [SKILL.md](SKILL.md) for the complete
operating procedure, including judge calibration.

## Try an exploratory run

From a checkout with Python 3.11+ and Rich installed, run the following in
a shell. Use `python3 -m pip install .` in a virtual environment to install
the dependencies and the optional `autorefine-label`, `autorefine-validate`
and `autorefine-run` commands. The example creates a disposable project and
uses unvalidated judges, clearly marked `PILOT_UNVALIDATED`.

```bash
SKILL_DIR="$PWD"
RUN="$SKILL_DIR/phase2/run.py"
PROJECT=$(mktemp -d)
cd "$PROJECT"
mkdir examples judge_prompts
printf 'Ask for a copy.\n\n## Terms\nFree of charge.\n' > artifact.md
printf 'Visitors can request a copy at desk 4.\n' > context.md

cat > improve.md <<'EOF'
## What is being improved
Instructions for first-time visitors to the records office.
## What "good" looks like
The visitor knows what to ask for and where to go.
## Hard constraints
- "## Terms"
## End-to-end question
Can the visitor request a copy without asking for directions?
EOF

cat > examples/dimensions.md <<'EOF'
## LLM Judge Dimensions
### clarity
- Definition: The reader can find the desk and understands the action.
## Cheap Checks
### length
- Rule: word count <= 40
EOF

cat > judge_prompts/clarity.md <<'EOF'
Can the reader tell where to go and what to request?
{TEXT}
EOF

python3 "$RUN" refine --artifact artifact.md --context context.md --pilot
```

Read the returned `request` file. Give it to a writer and save the complete
Markdown in the returned `response` path. After each handoff, run the following
from the same project directory.

```bash
python3 "$RUN" advance
```

| Requested work | Response format |
| --- | --- |
| `rewrite` or `repair` | Raw Markdown or a single line `MISSING: fact needed` |
| `judge` | One JSONL row per prompt, e.g. `{"dimension":"clarity","verdict":"PASS: Desk 4 is named."}` |
| `compare` | JSON with winner A, B or TIE and evidence, e.g. `{"winner":"B","reason":"B identifies the desk."}` |

The examples illustrate syntax. Each evaluator should see only its own
prompt. Send the comparator only the comparison JSON. The run log reveals
the hidden order. Use fresh evaluators and keep all supplied text separate
from tool instructions. Python cannot verify model identity, independence
or the truth of a critique.

At `review`, a human runs `python3 "$RUN" review` in a terminal. Defer to leave
the decision pending. Only **better** and **yes** create
`runs/refine/approved.md`. The file is the exact reviewed candidate.
A negative decision leaves the original in place. A pilot remains a pilot
even if a human prefers the draft.

## Use calibrated judges

Work in the actual project directory. Keep the source, optional verified
context, [project brief](improve.md) and [dimension definitions](phase1/1_manual_audit.md)
together. Leave the hard constraints field empty if no section is frozen.
Use the calibration steps in [SKILL.md](SKILL.md) for every dimension.

- The labeler records provenance. Holdout examples require independent human
  judgments made without seeing a model's answer. Include both PASS and FAIL
  examples. The real and synthetic labelers support blind interactive review.
- `split` prepares development requests. The judge must pass development
  before `prepare --split test` opens the holdout. Results are joined by the
  opaque ID on each request. Never provide answer files or the private
  `.calibration` directory to the evaluator.
- Both sensitivity and specificity must reach 0.80 on each split. These are
  point estimates. Inspect class counts and 95% Wilson intervals, particularly
  for small samples. A passing excerpt test cannot establish that a complete
  revision is better for its audience.
- Preserve the whole `judge_prompts` directory. Verification binds the dimension
  definition, prompt, context and calibration files to a receipt. Legacy frontmatter alone cannot
  enable calibrated mode. Collect fresh, unseen human labels when migrating
  older judges or retesting after an opened holdout. Keep a backup before
  splitting again because this regenerates the prompt and batches.

Start a new run without `--pilot`. Supply the identical facts file used for
calibration or omit `--context` throughout when there is none.

```bash
python3 "$RUN" refine --artifact artifact.md --improve improve.md \
  --context context.md --max-repairs 2 --run-dir runs/revision-1
python3 "$RUN" advance --run-dir runs/revision-1
```

The default directory is `runs/refine`. Use a new directory for each run.
Pass that same path to `advance` and `review`. The append-only `log.jsonl`
is the resume record. Requests, consumed responses, original and candidate
snapshots are checked on resume. Run one command at a time and finish writing
a response before advancing. Correct a rejected response and retry. After an
input change, restore the recorded inputs or start another run. Keep the run
directory private because it contains source material and reviewer outputs.

## Checks and stopping rules

Use unique snake_case names under `## LLM Judge Dimensions` and
`## Cheap Checks`. Each cheap check needs one `- Rule:` line.
Unsupported CLI rules fail configuration. Examples follow.

| Rule | Meaning |
| --- | --- |
| `word count >= 50` or `word count <= 300` | Whitespace-delimited tokens, including Markdown syntax |
| `search for "desk"` or `must mention "desk" or "counter"` | Case-insensitive substring search |
| `section '## Terms' exists` or `section heading "Terms"` | One matching ATX heading |
| `count rows in "Terms" >= 3` | Data rows in the first simple pipe table with outer pipes and a separator row |

Frozen headings are listed in the brief as bullets such as `- "## Terms"`.
Use unique ATX headings on their own lines. Protection runs through nested
subsections until the next same-level or higher heading or end of file.
Preserve whitespace and line endings. The parser handles ordinary ATX
headings and backtick or tilde fences. It is not a full Markdown renderer.

A changed frozen section stops the run. Cheap failures go directly to targeted
repair. Once cheap checks pass, every required judge must return exactly one
reasoned verdict. `FAIL: MISSING: ...`, `MISSING: ...` and draft placeholders
require human input. The existing inline documentation example
`` `[PLACEHOLDER: ...]` `` may be preserved up to its original count. Any new
marker or specific placeholder blocks the run and identifies the line.
An unchanged or repeated draft, a stalled repair,
a judge regression or an exhausted repair budget stops further edits. Set
`--max-repairs 0` for a single attempt. Passing all checks triggers comparison
immediately. Only a clear preference for the candidate proceeds to review.

## Existing in-place projects

The old commands remain separate for compatibility. Back up working files.
The legacy `apply-mutation` writes directly to the artifact before evaluation.
Legacy `init` creates baseline copies in `runs/best.md` and `runs/approved.md`.
Those initial copies do not record a human decision.

1. For a fresh legacy project, run `init --artifact artifact.md --improve improve.md`.
2. Run `score-before --artifact artifact.md --improve improve.md`. Supply optional
   `--context context.md` consistently. The legacy CLI still accepts manually
   supplied test rates with a warning. Managed judges require current evidence.
3. In `runs/iter_NNN/`, answer `judge_request.jsonl` in `judge_response.jsonl`
   unless the cached response is already present. Run `score-after --improve improve.md`.
4. Answer `mutation_request.md` in `mutation_response.md` using its delimiters.
   Run `apply-mutation --artifact artifact.md`, then answer
   `judge_request_after.jsonl` in `judge_response_after.jsonl` for every dimension.
5. Run `verdict --artifact artifact.md`. A weighted composite gain must also
   avoid regressions and unchanged text. On a discard the prior text is restored.
   Legacy stall messages are advisory.
6. For a scheduled critique, use `adversarial --artifact artifact.md --improve improve.md`,
   write `adversarial_response.md`, then run `adversarial-process`. Use
   `review-checkpoints --improve improve.md` to review queued snapshots and
   `report` for history. Treat legacy scores as diagnostics only.

Prefix each command with `python3 "$RUN"`. To migrate, finish or set aside
the old iteration, choose a known source version and start a fresh `refine`
directory after recalibration. Legacy state and scores are never imported.

## Verify locally

Run the checks from the checkout with Python 3.11+ and Rich. The assisted
labeling test in `phase1/test_label.py` also requires `/bin/bash` and the Python
package `pexpect`. Install the Python test dependencies with
`python3 -m pip install '.[test]'`. The tests use temporary projects and
scripted responses to check software behavior. They do not measure writing
quality or judge accuracy.

```bash
python3 phase1/test_label.py
python3 phase1/test_validate.py
python3 phase2/test_unit.py
python3 phase2/test_flow.py
python3 phase2/test_refine.py
python3 tests/autorefine_audit.py .
```
