# Log survey

<!-- Written by tools/log_survey.py. Edits here are overwritten. -->

What `ci_triage.logs` does to failed jobs from other public projects. One recent failed job
at a time, put through the same preparation the triage handler uses. Only the measurements
are kept, with a link to the job they came from; GitHub deletes the logs themselves after
a while.

**1 failed jobs from 1 projects.**

| Claim in `logs.py` or `tokens.py` | What the survey shows |
|---|---|
| Timestamps are a large share of the prompt | median 28% of the characters and 44% of the tokens |
| 1.18 characters per token is a safe worst case | held on 1 of 1; the densest log ran at 3.40 (astral-sh/uv) |
| The failure is in the tail | median share of failure lines kept: 91% at 4,000, 100% at 8,000, 100% at 16,000, 100% at 32,000 characters |
| What follows the last error is not worth paying for | it is a median of 2,326 characters, 2,326 at most, and it is cut |

A failure line is one in the failing step that mentions an error, a failure, an exception, a
traceback or a panic. It is a word list, so some passing tests are counted too.

| Date | Project | Language | Lines | Timestamps (chars / tokens) | Chars per token | Failure lines | Kept at 4,000 | Kept at 8,000 | Kept at 16,000 | Kept at 32,000 | After the last error |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 2026-12-21 | [astral-sh/uv](https://github.com/astral-sh/uv/actions/runs/50709429606/job/156476569687) | Rust | 2,559 | 28% / 44% | 3.40 | 11 | 10 | 11 | 11 | 11 | 2,326 |
