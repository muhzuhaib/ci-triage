"""The log survey: what it measures, what it picks, and when it runs.

No network. GitHub is an ``httpx.MockTransport`` behind the real client, and the
tokeniser is replaced by a splitter whose counts can be worked out by hand.
"""

from __future__ import annotations

import json
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

httpx = pytest.importorskip("httpx")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

import log_survey  # noqa: E402

from ci_triage.github import GitHubClient  # noqa: E402

MONDAY = date(2027, 3, 1)
STAMP = "2027-03-01T10:00:00.1234567Z "


def a_log(body: list[str]) -> str:
    return "\ufeff" + "".join(f"{STAMP}{line}\n" for line in body)


FAILING = a_log(
    ["Run pytest"]
    + [f"tests/test_{i}.py ......" for i in range(400)]
    + [
        "FAILED tests/test_api.py::test_retry - assert 3 == 2",
        "1 failed, 400 passed, 0 errors in 9.1s",
        "##[error]Process completed with exit code 1.",
        "Post job cleanup.",
        "Cleaning up orphan processes",
    ]
)


def words(text: str) -> int:
    return len(text.split())


# ------------------------------------------------------------ the measurement


def test_timestamps_are_counted_in_characters_and_tokens():
    result = log_survey.measure("job", a_log(["one two three"] * 10), words)
    assert result["lines"] == 10
    assert result["timestamp_char_share"] == pytest.approx(29 / 43, abs=0.01)
    assert result["timestamp_token_share"] == pytest.approx(1 / 4, abs=0.01)


def test_cleanup_after_the_last_error_is_measured():
    result = log_survey.measure("job", FAILING, words)
    assert result["chars_after_last_error"] == len(
        "Post job cleanup.\nCleaning up orphan processes\n"
    )


def test_a_log_without_an_error_marker_has_no_cleanup_figure():
    result = log_survey.measure("job", a_log(["FAILED x", "done"]), words)
    assert result["chars_after_last_error"] is None


def test_failure_lines_kept_grows_with_the_budget():
    early = a_log(["error: cannot find crate"] + ["Compiling"] * 2_000 + ["build failed"])
    kept = log_survey.measure("job", early, words)["failure_lines_kept"]
    assert kept["4000"] == 1
    assert kept["32000"] == 2


def test_progress_lines_do_not_make_dropped_errors_look_kept():
    # A carriage return, a colour code and a newline are two lines until the
    # code is removed, and one after.
    noisy = ["10%\r\x1b[K"] * 300 + ["error: early"] * 50 + ["Compiling one crate"] * 250
    result = log_survey.measure("job", a_log(noisy + ["##[error]Process completed"]), words)
    assert result["failure_lines_kept"]["4000"] <= 1


def test_counts_of_zero_and_the_exit_code_line_are_not_failure_lines():
    lines = ["0 failed, 12 passed", "##[error]Process completed with exit code 1.", "0 errors"]
    assert not any(log_survey.is_failure_line(line) for line in lines)


@pytest.mark.parametrize(
    "line",
    [
        "E   AssertionError: assert 3 == 2",
        "error[E0308]: mismatched types",
        "##[error]src/app.ts(4,1): error TS2322",
        "Traceback (most recent call last):",
        "thread 'main' panicked at src/lib.rs:4",
        "2 failed, 10 passed",
    ],
)
def test_failure_lines_are_recognised(line):
    assert log_survey.is_failure_line(line)


def test_only_the_step_that_failed_is_searched_for_failure_lines():
    log = a_log(
        ["##[group]Run make deps", "fatal: not a git repository (ignored)"]
        + ["##[group]Run pytest", "E  AssertionError", "##[error]Process completed with exit code 1."]
        + ["##[group]Run upload", "error: nothing to upload"]
    )
    assert log_survey.measure("job", log, words)["failure_lines"] == 1


def test_a_language_with_a_hash_in_its_name_is_not_a_comment(monkeypatch, tmp_path):
    listing = tmp_path / "projects.txt"
    listing.write_text("# note\na/b  C#\nc/d  Go  # why\n", encoding="utf-8")
    monkeypatch.setattr(log_survey, "PROJECTS", listing)
    assert log_survey.read_projects() == [("a/b", "C#"), ("c/d", "Go")]


def test_the_token_bound_is_checked_against_the_shipped_ratio():
    dense = log_survey.measure("job", a_log(["x"] * 4_000), lambda text: len(text))
    assert dense["bound_holds"] is False
    assert log_survey.measure("job", FAILING, words)["bound_holds"] is True


def test_the_shipped_ratio_is_the_one_in_the_price_table():
    prices = json.loads(
        (log_survey.ROOT / "src" / "ci_triage" / "prices.json").read_text(encoding="utf-8")
    )
    ratios = {m["chars_per_token"] for m in prices["models"].values() if m["provider"] == "openai"}
    assert ratios == {str(log_survey.CHARS_PER_TOKEN)}


# ------------------------------------------------------------------ the choice


def github(logs: dict[int, str | None]) -> GitHubClient:
    """A repository with one failed run per entry; ``None`` is an expired log."""

    def handle(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/actions/runs"):
            runs = [{"id": job, "name": "CI", "html_url": f"https://x/{job}"} for job in logs]
            return httpx.Response(200, json={"workflow_runs": runs})
        if path.endswith("/jobs"):
            job = int(path.split("/")[-2])
            return httpx.Response(
                200, json={"jobs": [{"id": job, "name": f"job {job}", "conclusion": "failure"}]}
            )
        text = logs[int(path.split("/")[-2])]
        return httpx.Response(404) if text is None else httpx.Response(200, text=text)

    return GitHubClient("token", client=httpx.Client(transport=httpx.MockTransport(handle)))


def test_expired_short_and_already_surveyed_logs_are_passed_over():
    client = github({1: None, 2: a_log(["short"]), 3: FAILING, 4: FAILING})
    job, run, text = log_survey.find_log(client, "octo/repo", seen={3})
    assert (job.id, run["id"], text) == (4, 4, FAILING)


def test_a_project_with_nothing_new_gives_none():
    assert log_survey.find_log(github({1: None}), "octo/repo", seen=set()) is None


def test_the_least_surveyed_project_is_next():
    projects = [("a/a", "Go"), ("b/b", "Go"), ("c/c", "Go")]
    done = [{"repo": "a/a"}, {"repo": "c/c"}]
    assert log_survey.order(projects, done, MONDAY)[0] == ("b/b", "Go")


def test_projects_that_never_have_a_log_do_not_block_the_rest(monkeypatch, tmp_path):
    # Unvisited projects sort first, so every dead one is ahead of the live one.
    projects = [(f"dead/{n}", "Go") for n in range(30)] + [("live/one", "Go")]
    done = tmp_path / "2027-02-26-live-one-1.json"
    done.write_text(json.dumps({"date": "2027-02-26", "repo": "live/one", "job_id": 1}))
    monkeypatch.setattr(log_survey, "SURVEY", tmp_path)
    monkeypatch.setattr(log_survey, "read_projects", lambda: projects)
    monkeypatch.setattr(
        log_survey,
        "find_log",
        lambda client, repo, seen: log_survey_hit(repo) if repo == "live/one" else None,
    )
    assert log_survey.survey_one(None, MONDAY, words)["repo"] == "live/one"


def test_a_log_that_breaks_the_measurement_does_not_stop_the_survey(monkeypatch, tmp_path):
    # The tokeniser is written in Rust, and its panics are not Exceptions.
    class Panic(BaseException):
        pass

    def find(client, repo, seen):
        if repo == "bad/json":
            raise ValueError("not JSON")
        text = "bad log" if repo == "bad/log" else FAILING
        return log_survey.JobRef(id=2, name="test", conclusion="failure"), {"id": 9}, text

    def count(text):
        if "bad log" in text:
            raise Panic
        return words(text)

    projects = [("bad/json", "Go"), ("bad/log", "Go"), ("live/one", "Go")]
    monkeypatch.setattr(log_survey, "SURVEY", tmp_path)
    monkeypatch.setattr(log_survey, "read_projects", lambda: projects)
    monkeypatch.setattr(log_survey, "order", lambda projects, done, day: projects)
    monkeypatch.setattr(log_survey, "find_log", find)
    assert log_survey.survey_one(None, MONDAY, count)["repo"] == "live/one"


def test_a_cancelled_survey_stops(monkeypatch):
    def cancel(*args):
        raise KeyboardInterrupt

    monkeypatch.setattr(log_survey, "find_log", cancel)
    with pytest.raises(KeyboardInterrupt):
        log_survey.survey_one(None, MONDAY, words)


def log_survey_hit(repo):
    return log_survey.JobRef(id=2, name="test", conclusion="failure"), {"id": 9}, FAILING


def test_the_project_list_is_valid():
    projects = log_survey.read_projects()
    repos = [repo for repo, _ in projects]
    assert len(repos) == len(set(repos)) >= 60
    assert all(repo.count("/") == 1 and language for repo, language in projects)


# ---------------------------------------------------------------- the schedule


def test_nothing_runs_at_the_weekend_or_after_the_last_day():
    saturday = date(2027, 3, 6)
    assert log_survey.quota(saturday) == log_survey.quota(saturday + timedelta(1)) == 0
    assert log_survey.LAST_DAY == date(2027, 12, 31)
    outside = [log_survey.LAST_DAY + timedelta(n) for n in range(1, 30)]
    outside += [log_survey.FIRST_DAY - timedelta(n) for n in range(1, 30)]
    assert sum(map(log_survey.quota, outside)) == 0


def test_the_number_of_logs_varies():
    weekdays = [MONDAY + timedelta(n) for n in range(100) if (MONDAY + timedelta(n)).weekday() < 5]
    assert {log_survey.quota(day) for day in weekdays} == {0, 1, 2}


def test_due_counts_what_already_ran_today(monkeypatch):
    monkeypatch.setattr(log_survey, "quota", lambda day: 2)
    assert log_survey.due(MONDAY, []) == 2
    assert log_survey.due(MONDAY, [{"date": "2027-03-01"}]) == 1
    assert log_survey.due(MONDAY, [{"date": "2027-03-01"}] * 3) == 0


# ------------------------------------------------------------------ the report


@pytest.fixture
def record():
    return {
        "date": "2027-03-01",
        "repo": "octo/repo",
        "language": "Go",
        "job": "test (ubuntu)",
        "job_id": 7,
        "url": "https://github.com/octo/repo/actions/runs/1/job/7",
        **log_survey.measure("test (ubuntu)", FAILING, words),
    }


def test_the_report_summarises_every_log(record):
    text = log_survey.report([record, {**record, "repo": "octo/other"}])
    assert "**2 failed jobs from 2 projects.**" in text
    assert "[octo/repo](https://github.com/octo/repo/actions/runs/1/job/7)" in text


def test_the_commit_message_states_the_finding(record):
    subject, blank, body = log_survey.message(record).split("\n", 2)
    assert subject == "Survey octo/repo: a 16,000 character tail keeps 2 of 2 failure lines"
    assert blank == "" and "\n" not in body.strip()


def test_a_step_that_failed_without_saying_why_is_reported_as_that(record):
    silent = {**record, "failure_lines": 0, "failure_lines_kept": {"16000": 0}}
    subject = log_survey.message(silent).split("\n", 1)[0]
    assert subject == "Survey octo/repo: the failing step never names an error"


def test_no_log_text_is_stored(record):
    assert "test_api" not in json.dumps(record)
