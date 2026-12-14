"""Unit tests for JamaUploader reconciliation, aggregation, and dry-run preview."""

from __future__ import annotations

from typing import Any

from pytest_jama.config import JamaConfig
from pytest_jama.models import (
    JamaItem,
    JamaTestRun,
    JamaTestRunStatus,
    TestCaseResult,
    TestOutcome,
)
from pytest_jama.uploader import JamaUploader


class FakeJamaClient:
    """In-memory stub implementing the JamaClient interface for uploader tests."""

    def __init__(self) -> None:
        self.items_by_id: dict[int, JamaItem] = {
            10: JamaItem(id=10, document_key="PROJ-REQ-10", item_type_id=24, name="Req 10"),
            11: JamaItem(id=11, document_key="PROJ-REQ-11", item_type_id=24, name="Req No TC"),
            20: JamaItem(id=20, document_key="PROJ-TC-20", item_type_id=26, name="TC 20"),
            21: JamaItem(id=21, document_key="PROJ-TC-21", item_type_id=26, name="TC 21"),
            22: JamaItem(id=22, document_key="PROJ-TC-22", item_type_id=26, name="TC Unmapped"),
        }
        self.downstream: dict[int, list[JamaItem]] = {
            10: [self.items_by_id[20]],
            11: [],
        }
        self.runs_by_cycle: dict[int, list[JamaTestRun]] = {
            500: [
                JamaTestRun(id=9001, test_case_id=20, status="NOT_RUN", name="Run 20"),
                JamaTestRun(id=9002, test_case_id=21, status="PASSED", name="Run 21"),
            ]
        }
        self.created_cycles: list[tuple[int, str]] = []
        self.updated_runs: list[tuple[int, JamaTestRunStatus, str | None, int | None]] = []

    def is_test_case_type(self, item_type_id: int) -> bool:
        return item_type_id == 26

    def get_item_by_id(self, item_id: int) -> JamaItem | None:
        return self.items_by_id.get(item_id)

    def get_item_by_document_key(self, document_key: str) -> JamaItem | None:
        for item in self.items_by_id.values():
            if item.document_key.upper() == document_key.upper():
                return item
        return None

    def get_downstream_related(self, item_id: int) -> list[JamaItem]:
        return self.downstream.get(item_id, [])

    def create_test_cycle(self, test_plan_id: int, name: str, **kwargs) -> int:
        new_id = 600 + len(self.created_cycles)
        self.created_cycles.append((test_plan_id, name))
        self.runs_by_cycle[new_id] = [
            JamaTestRun(id=9101, test_case_id=20, status="NOT_RUN", name="New Run 20"),
            JamaTestRun(id=9102, test_case_id=21, status="NOT_RUN", name="New Run 21"),
        ]
        return new_id

    def get_test_runs(self, test_cycle_id: int) -> list[JamaTestRun]:
        return self.runs_by_cycle.get(test_cycle_id, [])

    def update_test_run(
        self,
        test_run_id: int,
        status: JamaTestRunStatus,
        *,
        actual_results: str | None = None,
        duration_ms: int | None = None,
    ) -> None:
        self.updated_runs.append((test_run_id, status, actual_results, duration_ms))


def _base_config(**overrides: Any) -> JamaConfig:
    defaults: dict[str, Any] = dict(
        url="https://example.jamacloud.com",
        client_id="cid",
        client_secret="csecret",
        test_cycle_id=500,
    )
    defaults.update(overrides)
    return JamaConfig(**defaults)


def test_requirement_resolution_aggregation_and_existing_cycle_upload():
    client = FakeJamaClient()
    uploader = JamaUploader(client, _base_config())

    results = [
        TestCaseResult(
            nodeid="tests/test_a.py::test_1",
            name="test_1",
            classname="tests.test_a",
            outcome=TestOutcome.PASSED,
            duration_seconds=0.1,
            jama_refs=["PROJ-REQ-10"],
        ),
        TestCaseResult(
            nodeid="tests/test_a.py::test_2",
            name="test_2",
            classname="tests.test_a",
            outcome=TestOutcome.FAILED,
            duration_seconds=0.2,
            jama_refs=["PROJ-REQ-10"],
            message="boom",
        ),
        TestCaseResult(
            nodeid="tests/test_b.py::test_tc",
            name="test_tc",
            classname="tests.test_b",
            outcome=TestOutcome.PASSED,
            duration_seconds=0.05,
            jama_refs=["PROJ-TC-21"],
        ),
        TestCaseResult(
            nodeid="tests/test_c.py::test_missing",
            name="test_missing",
            classname="tests.test_c",
            outcome=TestOutcome.PASSED,
            jama_refs=["PROJ-REQ-999", "PROJ-REQ-11", "PROJ-TC-22"],
        ),
    ]

    summary = uploader.upload(results)

    assert summary.dry_run is False
    assert summary.updated_count == 2
    assert summary.unresolved_refs == ["PROJ-REQ-999"]
    assert summary.requirements_without_test_cases == ["PROJ-REQ-11"]
    assert summary.unmapped_test_cases == ["PROJ-TC-22 (id=22)"]

    # Worst-case wins: PASSED + FAILED -> FAILED on run 9001
    by_run = {a.test_run_id: a for a in summary.actions}
    assert by_run[9001].new_status is JamaTestRunStatus.FAILED
    assert by_run[9001].previous_status == "NOT_RUN"
    assert by_run[9001].source_refs == ["PROJ-REQ-10"]
    assert by_run[9001].duration_ms == 300
    assert by_run[9002].new_status is JamaTestRunStatus.PASSED
    assert len(client.updated_runs) == 2


def test_dry_run_against_existing_cycle_makes_no_mutations_and_shows_diff():
    client = FakeJamaClient()
    uploader = JamaUploader(client, _base_config(dry_run=True))

    results = [
        TestCaseResult(
            nodeid="tests/test_a.py::test_1",
            name="test_1",
            classname="tests.test_a",
            outcome=TestOutcome.PASSED,
            duration_seconds=0.1,
            jama_refs=["PROJ-REQ-10"],
        ),
    ]

    summary = uploader.upload(results)

    assert summary.dry_run is True
    assert summary.updated_count == 0
    assert summary.planned_count == 1
    assert client.updated_runs == []

    report = summary.format_report()
    assert "DRY-RUN" in report
    assert "PROJ-REQ-10" in report
    assert "PROJ-TC-20" in report
    assert "NOT_RUN -> PASSED" in report


def test_dry_run_against_test_plan_does_not_create_cycle():
    client = FakeJamaClient()
    config = _base_config(test_cycle_id=None, test_plan_id=77, cycle_name="RC1", dry_run=True)
    uploader = JamaUploader(client, config)

    results = [
        TestCaseResult(
            nodeid="tests/test_a.py::test_1",
            name="test_1",
            classname="tests.test_a",
            outcome=TestOutcome.PASSED,
            jama_refs=["PROJ-REQ-10"],
        ),
    ]

    summary = uploader.upload(results)

    assert client.created_cycles == []
    assert client.updated_runs == []
    assert summary.planned_count == 1
    assert summary.actions[0].test_run_id is None
    report = summary.format_report()
    assert "would create Test Cycle 'RC1'" in report
    assert "<new> -> PASSED" in report


def test_live_upload_creates_cycle_under_test_plan():
    client = FakeJamaClient()
    config = _base_config(test_cycle_id=None, test_plan_id=77, cycle_name="Nightly")
    uploader = JamaUploader(client, config)

    results = [
        TestCaseResult(
            nodeid="tests/test_a.py::test_1",
            name="test_1",
            classname="tests.test_a",
            outcome=TestOutcome.PASSED,
            jama_refs=["PROJ-REQ-10"],
        ),
    ]

    summary = uploader.upload(results)

    assert summary.test_cycle_created is True
    assert summary.test_cycle_id == 600
    assert client.created_cycles == [(77, "Nightly")]
    assert len(client.updated_runs) == 1
    assert client.updated_runs[0][0] == 9101
    assert client.updated_runs[0][1] is JamaTestRunStatus.PASSED
