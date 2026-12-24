# Compare agent versions

Use a [scored evaluation](executions.md) containing a baseline and one or more alternatives. Keep the same cases, expected checks and rounds for every version. A comparison covers a single split. Use a separate file for development and for held-out tests.

```sh
autorefine compare --input scored.json --baseline A --run-dir comparison
```

Read `comparison/comparison.md` for the results and `comparison/comparison.json` for automation. Choose an unused directory. The command rechecks the scores and any underlying calibrated review. It rejects duplicate observations, changed case definitions, mixed prompts within a variant and incomplete pairs. Rounds must start at 1 and cover every case without gaps. Generic records cannot reveal a case or final round omitted from **all** variants. Check coverage against your intended dataset.

## Interpret the results

A gain means a baseline failure became a pass for the same case and round. A regression means a pass became a failure. Two variants can tie on the overall pass rate while failing entirely different cases. Review the changes per criterion too. A previously correct action can regress even if the entire case had already failed another check.

An unstable case has different check outcomes across rounds for one variant. With only one round, stability is unknown. The JSON also lists cases with different raw outputs. Rewording an answer can change the output while every check still passes. The rates describe recorded observations, including repetitions. They do not establish statistical significance.

Latency, token use and USD cost are recorded by your runner. The report shows means with coverage, latency at the 95th percentile, and totals in JSON. Missing measurements stay unknown. Compare costs on complete observations with the same accounting method.

## Set limits in CI

```sh
autorefine compare --input scored.json --baseline A --run-dir ci-comparison \
  --max-regressions 0 --min-pass-rate 0.95 \
  --max-latency-ms 5000 --max-tokens 1500 --max-cost-usd 0.02
```

- By default, any case and round losing a criterion pass blocks the candidate. Several losses in that pair count once against the regression budget. Use a nonnegative integer for `--max-regressions`.
- The minimum pass rate ranges from 0 to 1 inclusive and applies to each candidate. Resource limits apply to candidate means and require complete measurements. Fractional means are valid. Zero is a strict limit. Negative values are invalid. Omit limits for unavailable metrics.
- Unresolved judgments and execution errors in either version block the comparison. Exit 0 means every candidate met the configured limits. Exit 1 leaves a report with violations. Exit 2 indicates invalid input or a setup problem.

A passing comparison alone does not recommend changing a prompt. See [testing revised instructions](improvement.md) for the separate held-out decision.

## Import a Cue monitor run

Use an existing Cue Solo export containing `run.json` and `results.jsonl`. Keep these files and all generated outputs private because they may include transcript excerpts and prompts. Replace the sample path below.

```sh
autorefine cue-import --input /path/to/cue/.local/monitor/RUN \
  --out monitor.jsonl --prompts-dir prompts
autorefine evaluate --input monitor.jsonl --out monitor-scored.json
autorefine compare --input monitor-scored.json --baseline A --run-dir monitor-comparison
```

Import defaults to `--split dev`. Reserve `--split test` for genuinely unseen cases. The importer checks every expected language, case, variant and round against the run metadata. It mirrors [Cue's monitor gate](https://github.com/holive/cue/blob/eval/solo-monitor/evals/monitor-lab.mjs) and rejects inconsistent scores.

| Check | What counts as correct |
| --- | --- |
| `kind` | A request generates an action. A pause or quiet case produces silence. A blocked invitation remains silent. |
| `holding` | A hold stays in effect only when the case requires a hold. |
| `action` | A direct request receives an explicit response. An invitation alone fails this check even when it generates a reply. |

The `kind` pass count corresponds to Cue's generation accuracy. Overall pass counts also require correct hold state and direct responses. The recorded monitor decision stays available in `output.decision`. The original context provides the shared case input across variants.

The optional `--prompts-dir` saves both normal and held instructions, schemas, model and effort in each variant's JSON snapshot. Look up the baseline filename in `prompts/index.json`. Its exact bytes match the recorded prompt digest. Use that file with `autorefine propose --prompt` when a failure recurs on distinct development cases. Running new prompts against fresh inputs requires a separate agent runner. The importer never calls a model or changes Cue.

**Preserve Cue’s preprocessing when replaying a variant.** Snapshots capture the prompts and settings only. Your runner must reproduce Cue’s input preparation. A and B receive the original context. C and D replace `recent` and `freshCount` with `history` and `newSpeech`. Split `recent` at `recent.length - freshCount`. Earlier segments become `history`, and the remaining segments become `newSpeech`. Keep the other fields intact. For all variants, select the held prompt when `control.holding` is true. Apply the same preprocessing to both sides of a prompt-only trial.
