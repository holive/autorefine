# Autorefine

Autorefine is a Python CLI that measures how often AI judges agree with human reviewers. Compare models or prompts on the same replies and see which mistakes each judge catches or lets through.

You run the models and supply the human ratings. Autorefine compares the recorded verdicts locally.

## Would you ship the revised judge?

We tested three prompts with the same model, Astra 6.3 (medium), on 160 held-out ChatGPT replies from [HaluEval](evals/halu-followup.md). We chose a balanced sample of 80 replies that human reviewers had flagged for hallucinations and 80 they had accepted.

| Judge prompt | Matched human ratings | False passes | False alarms | Abstentions |
| --- | ---: | ---: | ---: | ---: |
| Generic | 82/160 | 54 | 13 | 11 |
| Guidance and six labeled examples | 96/160 | 40 | 21 | 3 |
| Manual revision of the guided prompt | 97/160 | 37 | 23 | 3 |

We tightened the instructions to catch more mistakes. The judge let three fewer flagged replies through, but it also rejected two more replies that reviewers had accepted.

Agreement rose from 96 to 97 matches out of 160. Looking at the [individual verdicts](evals/halu-followup.csv), we found **five new matches and four regressions**. We kept the guided prompt as our baseline. This sample gave us little evidence that the revision would work better on new replies.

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

1. [Collect blind human ratings](docs/executions.md#add-a-human-calibrated-criterion) and [calibrate a judge](docs/profiles.md) with examples that should pass and fail.
2. [Compare models or prompts](docs/benchmark.md) on the same replies. Choose a candidate before opening the final test.
3. [Check agreement on a new project](docs/registry.md) with fresh human ratings.
4. [Test a prompt revision](docs/revision.md) when a mistake repeats. This experimental workflow suggests a starter instruction for you to edit and test on fresh cases. You decide whether to adopt it.

You can also [compare agent versions in CI](docs/comparison.md), [test an agent prompt change](docs/improvement.md) or [review a Markdown document](docs/getting-started.md).
