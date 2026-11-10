"""The columns hold the longest identifiers GitHub can send."""

from __future__ import annotations

from ci_triage.money import dollars_to_micros
from ci_triage.runs import JobStore
from ci_triage.schema import metadata
from ci_triage.webhook import parse_ledger_run_id

LONGEST_NAME = f"{'o' * 39}/{'r' * 100}"
LONGEST_RUN_ID = f"{LONGEST_NAME}#{2**63 - 1}.{2**63 - 1}"


def test_every_run_id_column_holds_the_longest_run_id():
    columns = [t.c.run_id for t in metadata.tables.values() if "run_id" in t.c]
    assert len(columns) >= 5
    assert [c.table.name for c in columns if c.type.length < len(LONGEST_RUN_ID)] == []


def test_a_run_of_the_longest_name_opens_and_queues(engine, ledger):
    """On Postgres, the CI job, this is the insert that used to raise DataError."""
    assert parse_ledger_run_id(LONGEST_RUN_ID)[0] == LONGEST_NAME
    assert ledger.open_run(LONGEST_RUN_ID, dollars_to_micros("0.05"))
    job = JobStore(engine).enqueue(f"workflow_run:{LONGEST_NAME}:1:1:completed", LONGEST_RUN_ID)
    assert job.run_id == LONGEST_RUN_ID
