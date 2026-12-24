# Autorefine

Review AI edits to Markdown against your own rules. Autorefine keeps the original intact and flags changes to protected sections.

“Ask for a copy” leaves a visitor guessing where to go. A reviewer can flag the missing desk number. If the office confirms the location, the writer can say “Ask for a copy at desk 4.”

## Try it with an agent

1. Open this repository in an agent that can run Python and request independent reviews.
2. Follow the [setup guide](docs/getting-started.md#setup) for Python 3.11+ and Rich.
3. Give the agent this prompt.

> Read SKILL.md and run the pilot example in docs/getting-started.md.
> Keep the Terms section exactly as written. Ask an independent reviewer
> whether a visitor knows where to go. If the checks pass, give a fresh
> reviewer only the blind comparison request. Show me both versions
> and the review command. Wait for my decision.

For a simple draft, try one direct edit first. On [ten short tasks](evals/README.md), it matched the longer workflows on reader questions with fewer steps.

[Use your own document](docs/getting-started.md#use-your-own-document) · [Checks and commands](docs/reference.md) · [Agent instructions](SKILL.md)
