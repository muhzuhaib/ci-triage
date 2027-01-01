# Log survey

<!-- Written by tools/log_survey.py. Edits here are overwritten. -->

What `ci_triage.logs` does to failed jobs from other public projects. One recent failed job
at a time, put through the same preparation the triage handler uses. Only the measurements
are kept, with a link to the job they came from; GitHub deletes the logs themselves after
a while.

**5 failed jobs from 5 projects.**

| Claim in `logs.py` or `tokens.py` | What the survey shows |
|---|---|
| Timestamps are a large share of the prompt | median 28% of the characters and 43% of the tokens |
| 1.18 characters per token is a safe worst case | held on 5 of 5; the densest log ran at 1.74 (vitejs/vite) |
| The failure is in the tail | median share of failure lines kept: 91% at 4,000, 100% at 8,000, 100% at 16,000, 100% at 32,000 characters |
| What follows the last error is not worth paying for | it is a median of 2,849 characters, 8,263 at most, and it is cut |

A failure line is one in the failing step that mentions an error, a failure, an exception, a
traceback or a panic. It is a word list, so some passing tests are counted too.

| Date | Project | Language | Lines | Timestamps (chars / tokens) | Chars per token | Failure lines | Kept at 4,000 | Kept at 8,000 | Kept at 16,000 | Kept at 32,000 | After the last error |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 2027-01-01 | [vitejs/vite](https://github.com/vitejs/vite/actions/runs/53053552220/job/164281486567) | TypeScript | 663 | 19% / 19% | 1.74 | 11 | 8 | 11 | 11 | 11 | 1,802 |
| 2027-01-01 | [gohugoio/hugo](https://github.com/gohugoio/hugo/actions/runs/52803157020/job/163445579312) | Go | 6,868 | 37% / 49% | 2.74 | 3 | 1 | 1 | 1 | 3 | 8,263 |
| 2026-12-30 | [dotnet/maui](https://github.com/dotnet/maui/actions/runs/52639761428/job/162898348701) | C# | 3,169 | 24% / 39% | 3.21 | 1 | 1 | 1 | 1 | 1 | 2,849 |
| 2026-12-29 | [netty/netty](https://github.com/netty/netty/actions/runs/52350014074/job/161960658802) | Java | 627 | 30% / 43% | 2.81 | 3 | 3 | 3 | 3 | 3 | 4,132 |
| 2026-12-21 | [astral-sh/uv](https://github.com/astral-sh/uv/actions/runs/50709429606/job/156476569687) | Rust | 2,559 | 28% / 44% | 3.40 | 11 | 10 | 11 | 11 | 11 | 2,326 |
