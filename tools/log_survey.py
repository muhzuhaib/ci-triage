"""Check the log preparation against failed jobs from other people's projects.

Why this script exists
----------------------
:mod:`ci_triage.logs` rests on three claims: that the runner's timestamps are
worth stripping, that the failure is in the tail, and that 1.18 characters per
token is a safe worst case. The first was measured on one log from this
repository and the third on short samples. One log is an anecdote.

This script takes a recent failed job from a public project, runs the package's
own preparation over it, and records what happened::

    python -m pip install -e ".[service]" tiktoken
    GITHUB_TOKEN=... python tools/log_survey.py next

Only measurements are stored, in ``survey/``, with a link to the job. The log
itself is never written to disk or committed: it belongs to the project it came
from. ``docs/log-survey.md`` is rebuilt from the stored measurements.

``.github/workflows/log-survey.yml`` runs it on weekdays, working through
``tools/log_survey_projects.txt`` and starting again when every project has been
visited.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import re
import statistics
import sys
import time
from collections import Counter
from collections.abc import Callable, Collection
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from ci_triage.github import GitHubClient, GitHubError, JobRef  # noqa: E402
from ci_triage.logs import LogSection, prepare_log, strip_colours, strip_timestamps  # noqa: E402
from ci_triage.tokens import upper_bound_tokens  # noqa: E402

SURVEY = ROOT / "survey"
REPORT = ROOT / "docs" / "log-survey.md"
PROJECTS = Path(__file__).resolve().parent / "log_survey_projects.txt"

#: The worst case ``prices.json`` ships for the tokeniser measured here.
CHARS_PER_TOKEN = Decimal("1.18")

BUDGETS = (4_000, 8_000, 16_000, 32_000)
HEADLINE = 16_000

#: A shorter log fits whole in the smallest budget and says nothing about tails.
MIN_CHARS = 5_000

#: The largest log seen was 114 MB, and tokenising it took a minute on its own.
MAX_CHARS = 20_000_000

#: How many logs the scheduled job surveys: one group per week, one digit per day
#: from Monday to Friday. Drawn at random once and then fixed.
FIRST_DAY = date(2026, 12, 21)
LAST_DAY = date(2027, 12, 31)
_WEEKS = """
    10000 01102 00000 20000 10000 01000 02100 02220 00002 21101 11011 02110 01110
    21000 10110 01010 10120 11201 00021 10020 01101 01001 20011 11002 11100 10111
    00110 12000 02011 01020 12002 22111 01000 00102 12000 21101 10000 10110 00110
    10012 01000 11001 00010 02000 10210 11100 00100 21201 10201 01220 12010 10011
    20212 01100
""".split()

_ERROR_MARKER = "##[error]"
_EXIT_CODE = re.compile(r"##\[error\]Process completed with exit code \d+")
_ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
_FAILURE = re.compile(
    r"##\[error\]"
    r"|(?<!\b0 )\b(?:errors?|failed|failures?|fatal|panicked|exception|traceback)\b"
    r"|\b\w+(?:Error|Exception)\b",
    re.IGNORECASE,
)


# ------------------------------------------------------------ the measurement


def is_failure_line(line: str) -> bool:
    """Whether a line says something went wrong.

    A word list, so a test called ``test_error_page`` counts when it passes.
    That noise is the same at every budget, which is what the comparison needs.
    The exit code line is left out: it closes every failed log and explains none.
    """
    return bool(_FAILURE.search(line)) and not _EXIT_CODE.search(line)


def failing_step(lines: list[str]) -> range:
    """The lines of the step that failed: from its ``Run`` line to the last error.

    Earlier steps mention errors too, in test names and compiler flags, and those
    lines are not what a diagnosis needs. The whole log when there is no marker.
    """
    marked = [i for i, line in enumerate(lines) if line.startswith(_ERROR_MARKER)]
    if not marked:
        return range(len(lines))
    end = marked[-1]
    start = max((i for i in range(end) if lines[i].startswith("##[group]Run ")), default=0)
    return range(start, end + 1)


def measure(name: str, raw: str, count_tokens: Callable[[str], int]) -> dict:
    """Run the package's own log preparation over one log and measure the result."""
    body = strip_timestamps(raw)
    # Counted as prepare_log counts them, after the colour codes are gone: removing
    # one can join two lines, and the numbers below are compared with its own.
    lines = strip_colours(body).splitlines(keepends=True)
    raw_tokens, tokens = count_tokens(raw), count_tokens(body)
    step = failing_step(lines)
    failures = [i for i in step if is_failure_line(lines[i])]
    marked = any(line.startswith(_ERROR_MARKER) for line in lines)

    kept = {}
    for budget in BUDGETS:
        dropped = prepare_log([LogSection(name, raw)], budget).dropped_lines
        kept[str(budget)] = sum(i >= dropped for i in failures)

    return {
        "lines": len(lines),
        "raw_chars": len(raw),
        "chars": len(body),
        "tokens": tokens,
        "timestamp_char_share": round(1 - len(body) / len(raw), 4),
        "timestamp_token_share": round(1 - tokens / raw_tokens, 4),
        "colour_code_char_share": round(sum(map(len, _ANSI.findall(body))) / len(body), 4),
        "chars_per_token": round(len(body) / tokens, 3),
        "bound_holds": tokens <= upper_bound_tokens(body, CHARS_PER_TOKEN),
        "chars_after_last_error": sum(map(len, lines[step.stop :])) if marked else None,
        "failure_lines": len(failures),
        "failure_lines_kept": kept,
    }


def token_counter() -> Callable[[str], int]:
    """Count tokens with o200k_base, a block of lines at a time.

    The tokeniser slows down badly on very long inputs. A block ends on a line
    break, where a token rarely spans, so the total moves by a few at most.
    """
    import tiktoken

    encoding = tiktoken.get_encoding("o200k_base")

    def count(text: str) -> int:
        total, block = 0, ""
        for line in text.splitlines(keepends=True):
            for start in range(0, len(line), 20_000):
                piece = line[start : start + 20_000]
                if len(block) + len(piece) > 20_000:
                    total += len(encoding.encode(block, disallowed_special=()))
                    block = ""
                block += piece
        return total + len(encoding.encode(block, disallowed_special=()))

    return count


# ------------------------------------------------------------------ the choice


def read_projects() -> list[tuple[str, str]]:
    """``OWNER/REPO  Language`` per line; blank lines and # comments are ignored."""
    projects = []
    for line in PROJECTS.read_text(encoding="utf-8").splitlines():
        line = re.split(r"(?:^|\s)#", line, maxsplit=1)[0].strip()
        if line:
            repo, language = line.split(None, 1)
            projects.append((repo, language))
    return projects


def order(projects: list[tuple[str, str]], done: list[dict], day: date) -> list[tuple[str, str]]:
    """Least surveyed first, shuffled by date within that.

    A project that never has a readable log stays at zero visits and so stays at
    the front. That is why ``survey_one`` goes down the whole list rather than
    giving up after the first few.
    """
    visits = Counter(record["repo"] for record in done)
    shuffled = random.Random(f"order {day.isoformat()}").sample(projects, len(projects))
    return sorted(shuffled, key=lambda project: visits[project[0]])


def find_log(
    client: GitHubClient, repo: str, seen: Collection[int]
) -> tuple[JobRef, dict, str] | None:
    """A recent failed job whose log is still there, long enough and new to us."""
    response = client._request(
        "GET", f"/repos/{repo}/actions/runs", params={"status": "failure", "per_page": 10}
    )
    for run in response.json().get("workflow_runs", []):
        try:
            jobs = client.failed_jobs(repo, run["id"])
        except GitHubError as exc:
            print(f"{repo}: {exc}", file=sys.stderr)
            continue
        for job in [job for job in jobs if job.id not in seen][:2]:
            try:
                text = client.job_log(repo, job.id)
            except GitHubError as exc:
                # Logs expire, and some jobs fail before writing one.
                print(f"{repo}: {exc}", file=sys.stderr)
                continue
            body = strip_timestamps(text)
            if MIN_CHARS <= len(body) < len(text) <= MAX_CHARS:
                return job, run, text
    return None


# ---------------------------------------------------------------- the schedule


def quota(day: date) -> int:
    """How many logs the schedule surveys on a day: none, one or two.

    Read from a fixed table, so every attempt on the same day gets the same
    answer. Weekends are always zero.
    """
    if not FIRST_DAY <= day <= LAST_DAY or day.weekday() >= 5:
        return 0
    return int(_WEEKS[(day - FIRST_DAY).days // 7][day.weekday()])


def records() -> list[dict]:
    """Every stored measurement, oldest first."""
    found = [json.loads(path.read_text(encoding="utf-8")) for path in SURVEY.glob("*.json")]
    return sorted(found, key=lambda record: (record["date"], record["repo"]))


def due(day: date, done: list[dict]) -> int:
    return max(quota(day) - sum(r["date"] == day.isoformat() for r in done), 0)


# ------------------------------------------------------------------ the report


def message(record: dict) -> str:
    """The commit message for one log: the finding first, the figures below."""
    kept = record["failure_lines_kept"][str(HEADLINE)]
    after = record["chars_after_last_error"]
    cleanup = f" The job wrote {after:,} more characters after its last error." if after else ""
    finding = (
        f"a {HEADLINE:,} character tail keeps {kept:,} of {record['failure_lines']:,} failure lines"
        if record["failure_lines"]
        else "the failing step never names an error"
    )
    return (
        f"Survey {record['repo']}: {finding}\n\n"
        f"One failed job of {record['lines']:,} lines. Timestamps were "
        f"{record['timestamp_char_share']:.0%} of the characters and "
        f"{record['timestamp_token_share']:.0%} of the tokens. What is left runs at "
        f"{record['chars_per_token']:.2f} characters per token, and the "
        f"{CHARS_PER_TOKEN} worst case "
        f"{'holds' if record['bound_holds'] else 'DOES NOT HOLD'}.{cleanup}\n"
    )


def _kept_share(record: dict, budget: int) -> float:
    return record["failure_lines_kept"][str(budget)] / record["failure_lines"]


def report(done: list[dict]) -> str:
    """The whole of docs/log-survey.md, rebuilt from the stored measurements."""
    lines = [
        "# Log survey",
        "",
        "<!-- Written by tools/log_survey.py. Edits here are overwritten. -->",
        "",
        "What `ci_triage.logs` does to failed jobs from other public projects. One recent failed job",
        "at a time, put through the same preparation the triage handler uses. Only the measurements",
        "are kept, with a link to the job they came from; GitHub deletes the logs themselves after",
        "a while.",
        "",
    ]
    if not done:
        return "\n".join(lines + ["Nothing measured yet.", ""])

    def median(key: str) -> float:
        return statistics.median(record[key] for record in done)

    densest = min(done, key=lambda record: record["chars_per_token"])
    held = sum(record["bound_holds"] for record in done)
    cleanup = [r["chars_after_last_error"] for r in done if r["chars_after_last_error"] is not None]
    with_failures = [record for record in done if record["failure_lines"]]
    lines += [
        f"**{len(done)} failed jobs from {len({r['repo'] for r in done})} projects.**",
        "",
        "| Claim in `logs.py` or `tokens.py` | What the survey shows |",
        "|---|---|",
        f"| Timestamps are a large share of the prompt | median {median('timestamp_char_share'):.0%} "
        f"of the characters and {median('timestamp_token_share'):.0%} of the tokens |",
        f"| {CHARS_PER_TOKEN} characters per token is a safe worst case | held on {held} of {len(done)}; "
        f"the densest log ran at {densest['chars_per_token']:.2f} ({densest['repo']}) |",
    ]
    if with_failures:
        shares = ", ".join(
            f"{statistics.median(_kept_share(r, budget) for r in with_failures):.0%} at {budget:,}"
            for budget in BUDGETS
        )
        lines.append(f"| The failure is in the tail | median share of failure lines kept: {shares} characters |")
    if cleanup:
        lines.append(
            f"| What follows the last error is not worth paying for | it is a median of "
            f"{statistics.median(cleanup):,.0f} characters, {max(cleanup):,} at most, and it is cut |"
        )
    lines += [
        "",
        "A failure line is one in the failing step that mentions an error, a failure, an exception, a",
        "traceback or a panic. It is a word list, so some passing tests are counted too.",
        "",
        "| Date | Project | Language | Lines | Timestamps (chars / tokens) | Chars per token | Failure lines | "
        + " | ".join(f"Kept at {budget:,}" for budget in BUDGETS)
        + " | After the last error |",
        "|---|---|---|---:|---:|---:|---:|" + "---:|" * len(BUDGETS) + "---:|",
    ]
    for r in reversed(done):
        after = "n/a" if r["chars_after_last_error"] is None else f"{r['chars_after_last_error']:,}"
        lines.append(
            f"| {r['date']} | [{r['repo']}]({r['url']}) | {r['language']} | {r['lines']:,} "
            f"| {r['timestamp_char_share']:.0%} / {r['timestamp_token_share']:.0%} "
            f"| {r['chars_per_token']:.2f} | {r['failure_lines']:,} | "
            + " | ".join(f"{r['failure_lines_kept'][str(budget)]:,}" for budget in BUDGETS)
            + f" | {after} |"
        )
    return "\n".join(lines + [""])


# ----------------------------------------------------------------- the command


def survey_one(
    client: GitHubClient,
    day: date,
    count_tokens: Callable[[str], int],
    *,
    minutes: float = 15,
) -> dict | None:
    """Measure one log from the next project that has one to offer."""
    done = records()
    seen = {record["job_id"] for record in done}
    deadline = time.monotonic() + 60 * minutes
    for repo, language in order(read_projects(), done, day):
        if time.monotonic() > deadline:
            break
        try:
            found = find_log(client, repo, seen)
            if found is None:
                print(f"{repo}: no failed log to read", file=sys.stderr)
                continue
            job, run, text = found
            measured = measure(job.name, text, count_tokens)
        except (KeyboardInterrupt, SystemExit):
            raise
        except BaseException as exc:
            # Whatever one project's log does, the next project is still there.
            # BaseException, because that is what a panic in the tokeniser raises.
            print(f"{repo}: {type(exc).__name__}: {exc}", file=sys.stderr)
            continue
        return {
            "date": day.isoformat(),
            "repo": repo,
            "language": language,
            "job": job.name,
            "job_id": job.id,
            "url": f"https://github.com/{repo}/actions/runs/{run['id']}/job/{job.id}",
            **measured,
        }
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Survey failed CI logs from public projects.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("due", help="how many logs the schedule still has to survey today")
    commands.add_parser("report", help="rebuild docs/log-survey.md")
    following = commands.add_parser("next", help="survey one more log")
    following.add_argument("--message", type=Path, help="also write a commit message here")
    args = parser.parse_args(argv)
    today = datetime.now(timezone.utc).date()

    if args.command == "due":
        print(due(today, records()))
        return 0
    if args.command == "next":
        client = GitHubClient(os.environ.get("GITHUB_TOKEN", ""))
        record = survey_one(client, today, token_counter())
        if record is None:
            print("no project had a failed log to read", file=sys.stderr)
            return 1
        # The day it finished: a run that crosses midnight counts towards the new day.
        record["date"] = datetime.now(timezone.utc).date().isoformat()
        SURVEY.mkdir(exist_ok=True)
        target = SURVEY / f"{record['date']}-{record['repo'].replace('/', '-')}-{record['job_id']}.json"
        target.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
        print(message(record), end="")
        if args.message:
            args.message.write_text(message(record), encoding="utf-8")
    REPORT.parent.mkdir(exist_ok=True)
    REPORT.write_text(report(records()), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
