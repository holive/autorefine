# Autorefine

Autorefine is a Python CLI for checking how often AI evaluators agree with human reviewers. Compare models or prompts on the same replies and see which mistakes each judge misses.

## Would you ship the revised judge?

In a [HaluEval follow-up](evals/halu-followup.md), we tested three prompts with the same model, Astra 6.3 (medium), on 160 held-out ChatGPT replies. Human reviewers had flagged 80 for hallucinations and accepted 80.

| Judge prompt | Matched humans | False passes | False alarms | Abstentions |
| --- | ---: | ---: | ---: | ---: |
| Generic | 82/160 | 54 | 13 | 11 |
| Guidance and six labeled examples | 96/160 | 40 | 21 | 3 |
| Revised prompt | 97/160 | 37 | 23 | 3 |

The revision went from 96 matches to 97. It agreed with human reviewers on five replies the previous prompt missed, but lost agreement on four others.

We kept the guided prompt for further testing. The four regressions outweighed the small gain on this sample. The revision let three fewer flagged replies through but rejected two more replies that humans accepted.

## Try it offline

Run this separate demo from a checkout on macOS or Linux with Python 3.11 or newer.

```sh
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install .
python3 tests/benchmark_demo.py
```

A student asks for a hint. One judge lets a complete solution through because the tutor wrote it in plain English. The demo uses scripted labels and verdicts and makes no model calls.

## Test your evaluator

The CLI runs locally. You supply the model outputs and human ratings.

1. [Collect blind human ratings](docs/executions.md#add-a-human-calibrated-criterion) and [calibrate a judge](docs/profiles.md) with examples that should pass and fail.
2. [Compare models or prompts](docs/benchmark.md) on the same replies. Choose a candidate before opening the final test.
3. [Check whether the judge works on a new project](docs/registry.md) with fresh human ratings.
4. [Try an experimental prompt revision](docs/revision.md) when a mistake repeats. Check which cases the change fixes and which it breaks.

You can also [compare agent versions in CI](docs/comparison.md), [test an agent prompt change](docs/improvement.md) or [review a Markdown document](docs/getting-started.md).
