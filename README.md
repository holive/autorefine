# Autorefine

Autorefine is a Python CLI that helps you figure out whether a change to an AI agent actually made it better.

## Why I built it

I wanted to improve [Cue](https://github.com/holive/cue), a real-time AI assistant that decides when to offer a suggestion and when to stay quiet.

Making it interrupt less often is easy. The harder part is knowing whether it started missing useful opportunities to help.

Here's a simulated comparison using Cue's evaluation dataset.

| | Original prompt | Revised prompt |
|---|---:|---:|
| Accuracy | 97.5% | 97.5% |
| Correct decisions | 78/80 | 78/80 |
| Mistakes fixed | — | 2 |
| New regressions | — | 2 |

Both prompts scored the same. They made different mistakes.

Autorefine caught both regressions and failed the CI check.

## How it works

Give Autorefine a set of recorded agent outputs and define what a good result looks like.

Some things are straightforward to check, like whether an agent returned valid JSON or stayed silent. Others require judgment. For those, you can calibrate an evaluator against examples you've labeled yourself and reuse it across future runs.

When you change a prompt or switch models, Autorefine compares the results case by case. It also tracks consistency, latency and cost.

If the same mistake keeps coming up, Autorefine can suggest a prompt revision and check whether it works on cases the revision was never based on.

## Getting started

- [Run your first evaluation](docs/executions.md)
- [Calibrate an evaluator](docs/profiles.md)
- [Compare prompts and models](docs/comparison.md)
- [Test a prompt revision](docs/improvement.md)

Autorefine runs locally. You bring your own agent and its recorded outputs.
