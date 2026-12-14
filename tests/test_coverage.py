"""Tests for requirement traceability coverage reports and CLI."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from pytest_jama.cli import main
from pytest_jama.coverage import compute_coverage
from pytest_jama.models import JamaItem, TestCaseResult, TestOutcome


class FakeCoverageClient:
    def get_item_types(self) -> dict[int, dict[str, Any]]:
        return {
            24: {"id": 24, "typeKey": "REQ", "category": "CORE"},
            26: {"id": 26, "typeKey": "TC", "category": "TEST_CASE"},
            30: {"id": 30, "typeKey": "FLD", "category": "CORE"},
        }

    def get_project_items(
        self,
        project_id: int,
        *,
        item_type_ids: list[int] | None = None,
    ) -> list[JamaItem]:
        assert project_id == 42
        assert item_type_ids == [24]
        return [
            JamaItem(id=1, document_key="PROJ-REQ-1", item_type_id=24, name="Boot time"),
            JamaItem(id=2, document_key="PROJ-REQ-2", item_type_id=24, name="Voltage rail"),
            JamaItem(id=3, document_key="PROJ-REQ-3", item_type_id=24, name="Thermal limit"),
        ]


def test_compute_coverage_report_formats():
    results = [
        TestCaseResult(
            nodeid="tests/test_boot.py::test_boot",
            name="test_boot",
            classname="tests.test_boot",
            outcome=TestOutcome.PASSED,
            jama_refs=["PROJ-REQ-1", "PROJ-REQ-999"],
        ),
        TestCaseResult(
            nodeid="tests/test_power.py::test_rail",
            name="test_rail",
            classname="tests.test_power",
            outcome=TestOutcome.PASSED,
            jama_refs=["2"],
        ),
    ]

    report = compute_coverage(FakeCoverageClient(), 42, results)
    assert report.total_requirements == 3
    assert report.covered_count == 2
    assert report.uncovered_count == 1
    assert report.coverage_percent == pytest.approx(66.67)
    assert [r.document_key for r in report.uncovered_requirements] == ["PROJ-REQ-3"]
    assert report.orphan_refs == ["PROJ-REQ-999"]

    table = report.format_table()
    assert "2/3 (66.7%)" in table
    assert "PROJ-REQ-3" in table
    assert "PROJ-REQ-999" in table

    md = report.format_markdown()
    assert "## Jama Requirement Coverage" in md
    assert "`PROJ-REQ-1`" in md
    assert "`PROJ-REQ-3`" in md


def test_cli_coverage_threshold_and_json(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
):
    xml = tmp_path / "junit.xml"
    xml.write_text(
        '<testsuite><testcase classname="t" name="test_one" time="0.1">'
        '<properties><property name="jama" value="PROJ-REQ-1"/></properties>'
        "</testcase></testsuite>",
        encoding="utf-8",
    )

    class StubClient(FakeCoverageClient):
        def __init__(self, config: Any) -> None:
            self.config = config

        def __enter__(self) -> StubClient:
            return self

        def __exit__(self, *args: Any) -> None:
            return None

    monkeypatch.setattr("pytest_jama.cli.JamaClient", StubClient)

    # Below threshold -> exit code 2
    rc_fail = main(
        [
            "coverage",
            str(xml),
            "--url",
            "https://example.jamacloud.com",
            "--client-id",
            "cid",
            "--client-secret",
            "csecret",
            "--project",
            "42",
            "--min-coverage",
            "80",
            "--json",
        ]
    )
    assert rc_fail == 2
    payload = json.loads(capsys.readouterr().out)
    assert payload["covered_count"] == 1
    assert payload["total_requirements"] == 3

    # Above threshold -> exit code 0
    rc_ok = main(
        [
            "coverage",
            str(xml),
            "--url",
            "https://example.jamacloud.com",
            "--client-id",
            "cid",
            "--client-secret",
            "csecret",
            "--project",
            "42",
            "--min-coverage",
            "30",
            "--markdown",
        ]
    )
    assert rc_ok == 0
    assert "PROJ-REQ-2" in capsys.readouterr().out
