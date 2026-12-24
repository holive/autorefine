# Autorefine

Autorefine helps AI agents rewrite and review Markdown documents. Give your agent a draft and a goal for the reader. You can also supply verified facts and mark sections to keep unchanged.

The agent edits a separate copy and fixes specific problems an independent reviewer finds. A second reviewer compares both versions without knowing which is new. Only a revision the reviewer prefers goes to you for approval. Your original stays intact.

For example, a visitor needs a copy of a record. The office confirms that desk 4 handles requests. The fee statement must stay exactly as written.

| Before | After |
| --- | --- |
| Ask for a copy. | Ask for a copy **at desk 4**. |
| Free of charge. | Free of charge. |

## Try it with an agent

1. Open this repository in an AI agent that can run Python and ask other agents to review its work.
2. Follow the [setup guide](docs/getting-started.md#setup) to install the tools.
3. Paste this prompt into the agent’s chat.

```text
Follow SKILL.md and run the records office example in docs/getting-started.md.
Make sure a first-time visitor knows what to ask for and where to go.
Keep the Terms section unchanged. Show me both versions, explain what
the reviewers found and wait for my decision.
```

For simple edits, one rewrite may be enough. In our [ten-task pilot](evals/README.md), an AI reader answered just as many questions correctly after one rewrite as after the longer workflows.

[Use your own document](docs/getting-started.md#use-your-own-document) · [Checks and commands](docs/reference.md) · [Agent instructions](SKILL.md)
