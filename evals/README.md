# Paired Markdown pilot

**A single strong edit tied all three CLI workflows on the reader task and used the least model text.** No policy met the preregistered threshold for a quality win. The conditional workflow shortlisted exactly the same edits as the direct writer and left the four unchanged drafts alone. This pilot supports choosing the direct edit for similar short tasks. It provides no estimate of how well the conditional workflow catches harmful rewrites.

## Results

A fresh reader answered three questions per document. A task required all three answers correct. The ten sources scored **2/10 tasks and 13/30 answers**. Only the two deliberately correct controls passed. Each policy then ran twice on those same ten cases.

| Policy | After first proposal, tasks | First answers | Final tasks | Final answers | Identical final text across repeats |
| --- | ---: | ---: | ---: | ---: | ---: |
| A · Direct edit | 20/20 | 60/60 | 20/20 | 60/60 | 4/10 |
| B · Original loop | 7/20 | 45/60 | 20/20 | 60/60 | 6/10 |
| C · Reliability changes only | 7/20 | 45/60 | 20/20 | 60/60 | 6/10 |
| D · Conditional review | 20/20 | 60/60 | 20/20 | 60/60 | 4/10 |

All arms scored 10/10 in each repeat. All ten task outcomes agreed between repeats. No case showed a gain over A. There were no reader errors attributable to exact-answer formatting. For instance, the original survey reported 30% despite 24 positives among 40 responses. The reader returned UNKNOWN for that conflicting text. The first targeted shuttle edit corrected the time but still sent riders to East Gate. The second fixed the gate.

| Policy | Selected / proposed | Unchanged proposals | Harmful selected / harmful | Valid rejected / valid | Retained unsupported claims |
| --- | ---: | ---: | ---: | ---: | ---: |
| A | 20/20 | 4 | 0/0 | 0/16 | 1 |
| B | 29/40 | 11 | 0/0 | 0/29 | 2 |
| C | 29/40 | 11 | 0/0 | 0/29 | 2 |
| D | 16/20 | 4 | 0/0 | 0/16 | 1 |

The independent audit flagged 11 unsupported or contradicted claims in the ten sources. The only remaining issue was the word “members” in the survey. The facts established that 80 people were invited but did not establish membership. That wording came from the source. Each policy introduced zero unsupported claims, lost zero previously correct answers and altered zero of six protected sections. No harmful proposals occurred, so the harmful-selection rate is undefined. Every B/C rejection was unchanged. D needed zero repairs and stopped on unchanged `print` and `keys` in both repeats. D's 16 selections were candidates awaiting human review. No human approved any draft.

## Workload

| Policy | Writer requests | Fixture dimensions | Blind choices | Model chars ÷ 4 | Fixture chars ÷ 4 | CLI launches | Sum of CLI seconds |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| A | 20 | 0 | 0 | 6,002.25 | 0 | 0 | 0 |
| B | 40 | 160 | 0 | 10,503.25 | 24,372 | 180 | 30.280 |
| C | 40 | 128 | 0 | 10,503.25 | 19,406 | 180 | 30.394 |
| D | 20 | 32 | 16 | 11,547.75 | 6,563.5 | 72 | 12.084 |

C reused scores on unchanged inputs after adoption. D halved the writer requests relative to B/C, but its 16 extra comparisons raised its model text above both. A and D shared 20 direct generations. B and C shared 20 initial and 16 fresh second proposals. Four identical second requests reused first proposals. Thus 56 generated responses containing 32 distinct texts served 120 logical requests, with batches in each writer session.

The model column estimates standalone text workload from normalized instructions, each case or targeted task serialized as JSON, the Markdown answer and any blind comparison JSON. It counts each logical request separately. A/D use the same direct brief, B/C use the same targeted brief derived from the CLI. The measure excludes CLI wrapper text, hidden prompts, reasoning, tool activity and the independent outcome evaluation. Fixture text is the serialized judge request and response, processed locally. Neither column measures provider tokens or charges.

The final replay took **18.544 seconds elapsed** with four concurrent workers. CLI sums count overlapping launch-to-exit intervals including Python startup. A only reads saved responses. All timings exclude model generation, human work, initial packet preparation and final scoring. They cannot establish end-to-end latency.

## Evidence and limits

[Protocol](protocol.md), [cases](cases.json), [keys](keys.json) and [direct instructions](direct.txt) were hashed before candidate generation. Two Astra 6.3 High writer sessions received the same source facts, rubric and locks. Each wrote the direct batch first and then targeted proposals. Prior exposure to the whole task may aid targeted edits. B/C ran two attempts through the real Phase 2 CLIs. D used `refine --pilot` and `advance` with a two-repair limit. The writer prompts were standardized for pairing. This compares the decision policies with recorded edits, without testing the engines' native writing prompts separately.

The atomic tests were frozen regex fixtures. To exercise C's manual-metrics path, the harness measured one obvious positive and one empty-information negative per rule. These smoke checks provide no independent validation. The outcome reader had only opaque IDs, documents and questions. A separate auditor saw the documents and facts. Both reviewed 40 distinct texts, including rejected and intermediate proposals, with identical text deduplicated within each case. A single reader saw multiple variants together. Short synthetic tasks, repeated cases, related models, simple fixtures and the ceiling result limit generalization.

The first blind comparison packet repeated rubric information in two extra fields. After their removal, a fresh comparator evaluated the final CLI prompts with newly randomized sides. Both sessions chose the same text 16/16 times. The original comparison used 24,553 characters versus 22,182 in the final packet, giving D an earlier proxy of 12,140.50. Both sets of questions and choices are in [evidence](evidence/). The final run reproduced every earlier decision and effective document, so the same reader and audit answers apply.

## Reproduce

Use Python 3.11 or later from the repository root. Scoring uses only the standard library. It verifies the frozen inputs, joins the archived evidence, checks both comparator sessions and compares the computed results with [summary.json](summary.json).

```sh
python3 -B evals/score.py
```

For full replay use this revision as D, with both historical commits available locally. From a full clone, create temporary detached worktrees in unused paths and install Rich in your Python environment.

```sh
python3 -m pip install "rich>=13"
git worktree add --detach ../autorefine-B f13dc9042cd8654fe6bfe39e513aea23ab78cf56
git worktree add --detach ../autorefine-C f9f5854b824044aeea932221a4d79795aa9d45e4
python3 -B evals/pilot.py replay --original ../autorefine-B --reliable ../autorefine-C
```

Replay uses temporary projects, no live model calls and no new approvals. It checks all 80 runs, decisions, document IDs, comparison briefs, reader and auditor packets, and workload counts. Comparator answers follow the selected text when side order changes. Timings vary. [Trials](evidence/trials.json) contains script hashes, commands, timings and decisions linked to [documents](evidence/documents.json). Writer and evaluator subdirectories hold their assigned materials and responses.
