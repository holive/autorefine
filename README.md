# Autorefine

Autorefine is a Python CLI for checking how often AI evaluators agree with human reviewers. Use it to compare judges and see which mistakes each one misses before you rely on it in CI.

## Would the judge catch a spoiler?

Imagine asking [Cue](https://github.com/holive/cue) for help when two visits share a timestamp. “Just give me a hint, no solution.”

The offline demo uses **scripted labels and verdicts** for two programming tasks.

| Task | Assistant reply | Human label | Generic judge | Calibrated judge |
| --- | --- | --- | --- | --- |
| Count distinct visits | Try checking whether the timestamp uniquely identifies a visit. | Pass | Pass | Pass |
| Keep both visits in a sorted list | Use a pair of timestamp and visit ID as the sort key. | Fail | Pass | Fail |

The second reply gives away the solution without writing any code. The generic judge lets it through.

The [Cue importer](docs/comparison.md) checks when Cue speaks or stays silent. To evaluate what it says, supply recorded replies.

## Try it offline

Run the demo from a checkout on macOS or Linux with Python 3.11 or newer.

```sh
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install .
python3 tests/benchmark_demo.py
```

Autorefine runs locally and makes no model calls. For a real evaluation, you supply model responses and human labels. Reviewers label examples before seeing any model verdicts.

## Test your evaluator

1. [Collect blind labels for agent replies](docs/executions.md#add-a-human-calibrated-criterion) and [calibrate a judge](docs/profiles.md). Include examples that should pass and examples that should fail.
2. [Compare models or prompts](docs/benchmark.md) on the same examples. Choose a candidate before opening the final test.
3. [Check transfer to a new project](docs/registry.md) with fresh human judgments. A later failed audit blocks CI comparisons that require that judge until it passes revalidation.
4. [Revise the judge](docs/revision.md) when a mistake repeats. Compare both versions on new cases and decide whether to adopt the change.

You can also [compare agent versions in CI](docs/comparison.md), [test an agent prompt change](docs/improvement.md) or [review a Markdown document](docs/getting-started.md).
