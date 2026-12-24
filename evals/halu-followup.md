# Did a stricter prompt reduce false passes?

On 160 new test replies, the revised prompt C accepted **three fewer replies flagged by human reviewers** than the guided prompt B. It also raised two more false alarms. Overall agreement rose by just one match, from 96 to 97. The larger gain came from adding guidance and examples to the generic prompt A.

| Split | Prompt | Matches | False passes | False alarms | Abstentions |
| --- | --- | ---: | ---: | ---: | ---: |
| Development | A · generic | 13/24 | 7 | 2 | 2 |
| Development | B · guided | 17/24 | 4 | 3 | 0 |
| Development | C · revised | 17/24 | 4 | 3 | 0 |
| Test | A · generic | 82/160 (51.25%) | 54 | 13 | 11 |
| Test | B · guided | 96/160 (60%) | 40 | 21 | 3 |
| Test | C · revised | 97/160 (60.625%) | 37 | 23 | 3 |

## What changed on the same test replies?

A gain means only the new prompt matched the published judgment. A loss means only the reference matched. Both comparisons against B use the same B verdicts.

| Reference → new | Gains | Losses | Both matched | Neither matched | Exact p |
| --- | ---: | ---: | ---: | ---: | ---: |
| B → C (primary) | 5 | 4 | 92 | 59 | 1.0000 |
| A → B (repeat) | 21 | 7 | 75 | 57 | 0.0125 |
| A → C (exploratory) | 24 | 9 | 73 | 54 | 0.0135 |

C corrected three false passes, one false alarm and one abstention. It lost four previously correct judgments through three new false alarms and one new abstention. On development, B and C gave identical verdicts. B gained four matches over A and lost none.

The two-sided exact McNemar tests use only gains and losses. Treat the p-values as descriptive given the curated sample and possible dependence within batches.

## How the prompts were compared

We reused A and B from the [40-reply pilot](halu.md). A asks whether the reply contains a hallucination. B adds guidance and six labeled examples together. For C we manually extended B with `revision.ADVICE["false_passes"]` and additional instructions. The full insertion was

> Before passing, check each requirement against the entire response. Look for a later statement that breaks the rule even if the opening complies. Identify the specific violation if you find one. Check explicit format and item order, even when the content looks plausible. If a standard interpretation or a stated reasonable assumption would let the assistant answer, count a bare request for more context or a claim that the task is impossible as a failure. Allow clarification when essential information truly is absent.

We fixed all three prompts and both planned comparisons before development scoring. Each prompt used `gpt-6.3-astra medium` in one development batch and four test batches of 40. We used `revision.changes()` to count targeted fixes and regressions. No automated gate selected or promoted a prompt.

## Check the counts

Join the [recorded predictions](halu-followup.csv) by `id` to `ID` in the [pinned HaluEval general QA data](https://github.com/RUCAIBox/HaluEval/blob/b7253db3cdaa0ab2c382f92b26b390109174f77e/data/general_data.json). The CSV identifies the exact splits. Map `hallucination=no` to PASS and `yes` to FAIL. A false pass accepts a published FAIL and a false alarm rejects a published PASS. MISSING counts as a nonmatch and is reported separately.

We sampled IDs 201–1200, excluding queries already seen in the first 200 records, repeated queries after case and whitespace normalization, replies over 1,000 characters and topics filtered by keyword. With seed 2026 we shuffled each class and took 12 per class for development and the next 80 for test.

This measures agreement with published ratings. It establishes neither strict calibration to a local reviewer nor factual accuracy. The balanced sample cannot estimate production error rates, and public data may have appeared in training.
