"""Unit tests for JamaUploader reconciliation, aggregation, and dry-run preview."""

from __future__ import annotations

from typing import Any

from pytest_jama.config import JamaConfig
from pytest_jama.models import (
    JamaItem,
    JamaTestRun,
    JamaTestRunStatus,
    StepResult,
    TestCaseResult,
    TestOutcome,
)
from pytest_jama.uploader import JamaUploader, collect_build_metadata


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
        self.updated_run_extras: list[dict[str, Any]] = []
        self.uploaded_attachments: list[tuple[int, str]] = []
        self.linked_attachments: list[tuple[int, int]] = []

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

    def get_test_run(self, test_run_id: int) -> dict[str, Any]:
        return {
            "id": test_run_id,
            "fields": {
                "testRunSteps": [
                    {"action": "Power on", "expectedResult": "LED green", "status": "NOT_RUN"},
                    {"action": "Measure V", "expectedResult": "3.3V", "status": "NOT_RUN"},
                ]
            },
        }

    def update_test_run(
        self,
        test_run_id: int,
        status: JamaTestRunStatus,
        *,
        actual_results: str | None = None,
        duration_ms: int | None = None,
        test_run_steps: list[dict[str, Any]] | None = None,
        custom_fields: dict[str, Any] | None = None,
    ) -> None:
        self.updated_runs.append((test_run_id, status, actual_results, duration_ms))
        self.updated_run_extras.append(
            {"steps": test_run_steps, "custom_fields": custom_fields}
        )

    def upload_attachment(
        self,
        project_id: int,
        file_path: Any,
        *,
        description: str = "",
    ) -> int:
        att_id = 8000 + len(self.uploaded_attachments)
        self.uploaded_attachments.append((project_id, str(file_path)))
        return att_id

    def attach_to_test_run(self, test_run_id: int, attachment_id: int) -> None:
        self.linked_attachments.append((test_run_id, attachment_id))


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


def test_steps_attachments_custom_fields_and_build_metadata(tmp_path):
    log_file = tmp_path / "serial.log"
    log_file.write_text("ok", encoding="utf-8")

    client = FakeJamaClient()
    config = _base_config(
        project_id=42,
        custom_fields={"hw_rev": "revB"},
    )
    uploader = JamaUploader(client, config)

    results = [
        TestCaseResult(
            nodeid="tests/test_hw.py::test_steps",
            name="test_steps",
            classname="tests.test_hw",
            outcome=TestOutcome.PASSED,
            jama_refs=["PROJ-REQ-10"],
            attachments=[str(log_file)],
            steps=[
                StepResult(step_index=1, status=JamaTestRunStatus.PASSED, actual_result="LED on"),
                StepResult(step_index=2, status=JamaTestRunStatus.PASSED, actual_result="3.31V"),
            ],
        )
    ]

    summary = uploader.upload(results)
    assert summary.actions[0].steps_updated == 2
    assert summary.actions[0].attachments_uploaded == ["serial.log"]
    assert client.uploaded_attachments == [(42, str(log_file))]
    assert client.linked_attachments == [(9001, 8000)]

    extras = client.updated_run_extras[0]
    assert extras["custom_fields"] == {"hw_rev": "revB"}
    assert extras["steps"][0]["status"] == "PASSED"
    assert extras["steps"][0]["notes"] == "LED on"
    assert extras["steps"][1]["notes"] == "3.31V"

    meta = collect_build_metadata(
        {
            "GITHUB_SHA": "abcdef1234567890",
            "GITHUB_REF_NAME": "main",
            "GITHUB_SERVER_URL": "https://github.com",
            "GITHUB_REPOSITORY": "tfcollins/pytest-jama",
            "GITHUB_RUN_ID": "99",
        }
    )
    assert meta["commit"] == "abcdef123456"
    assert meta["branch"] == "main"
    assert meta["build_url"] == "https://github.com/tfcollins/pytest-jama/actions/runs/99"
