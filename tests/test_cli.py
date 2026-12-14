"""Unit tests for the standalone pytest-jama CLI."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from pytest_jama.cli import main
from pytest_jama.models import JamaItem, JamaTestRun, JamaTestRunStatus

SAMPLE_XML = """<?xml version="1.0" encoding="utf-8"?>
<testsuite name="pytest" tests="2">
  <testcase classname="tests.test_app" name="test_pass" time="0.100">
    <properties>
      <property name="jama" value="PROJ-REQ-101"/>
    </properties>
  </testcase>
  <testcase classname="tests.test_app" name="test_fail" time="0.200">
    <properties>
      <property name="jama" value="PROJ-TC-202"/>
    </properties>
    <failure message="AssertionError">assert False</failure>
  </testcase>
</testsuite>
"""


def test_cli_inspect_text_and_json(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    xml = tmp_path / "report.xml"
    xml.write_text(SAMPLE_XML, encoding="utf-8")

    rc = main(["inspect", str(xml)])
    assert rc == 0
    out = capsys.readouterr().out
    assert "PROJ-REQ-101" in out
    assert "PROJ-TC-202" in out

    rc_json = main(["inspect", str(xml), "--json"])
    assert rc_json == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["marked_tests"] == 2
    assert payload["results"][0]["jama_refs"] == ["PROJ-REQ-101"]


def test_cli_upload_dry_run_and_json(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
):
    xml = tmp_path / "report.xml"
    xml.write_text(SAMPLE_XML, encoding="utf-8")

    updated: list[tuple[int, JamaTestRunStatus]] = []

    class StubClient:
        def __init__(self, config):
            self.config = config

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

        def ping(self):
            return {"username": "tester", "firstName": "Ada", "lastName": "Lovelace"}

        def is_test_case_type(self, item_type_id: int) -> bool:
            return item_type_id == 26

        def get_item_by_document_key(self, key: str):
            mapping = {
                "PROJ-REQ-101": JamaItem(id=10, document_key="PROJ-REQ-101", item_type_id=24),
                "PROJ-TC-202": JamaItem(id=21, document_key="PROJ-TC-202", item_type_id=26),
            }
            return mapping.get(key)

        def get_downstream_related(self, item_id: int):
            if item_id == 10:
                return [JamaItem(id=20, document_key="PROJ-TC-201", item_type_id=26)]
            return []

        def get_test_runs(self, cycle_id: int):
            return [
                JamaTestRun(id=5001, test_case_id=20, status="NOT_RUN"),
                JamaTestRun(id=5002, test_case_id=21, status="PASSED"),
            ]

        def update_test_run(self, test_run_id: int, status: JamaTestRunStatus, **kwargs):
            updated.append((test_run_id, status))

    monkeypatch.setattr("pytest_jama.cli.JamaClient", StubClient)

    # check-auth
    rc_auth = main(
        [
            "check-auth",
            "--url",
            "https://example.jamacloud.com",
            "--client-id",
            "cid",
            "--client-secret",
            "csecret",
        ]
    )
    assert rc_auth == 0
    assert "Ada Lovelace (tester)" in capsys.readouterr().out

    # dry-run table
    rc_dry = main(
        [
            "upload",
            str(xml),
            "--url",
            "https://example.jamacloud.com",
            "--client-id",
            "cid",
            "--client-secret",
            "csecret",
            "--cycle",
            "123",
            "--dry-run",
        ]
    )
    assert rc_dry == 0
    dry_out = capsys.readouterr().out
    assert "DRY-RUN" in dry_out
    assert "NOT_RUN -> PASSED" in dry_out
    assert "PASSED -> FAILED" in dry_out
    assert updated == []

    # dry-run JSON
    rc_json = main(
        [
            "upload",
            str(xml),
            "--url",
            "https://example.jamacloud.com",
            "--client-id",
            "cid",
            "--client-secret",
            "csecret",
            "--cycle",
            "123",
            "--dry-run",
            "--json",
        ]
    )
    assert rc_json == 0
    data = json.loads(capsys.readouterr().out)
    assert data["dry_run"] is True
    assert data["planned_count"] == 2
    assert data["updated_count"] == 0

    # live upload
    rc_live = main(
        [
            "upload",
            str(xml),
            "--url",
            "https://example.jamacloud.com",
            "--client-id",
            "cid",
            "--client-secret",
            "csecret",
            "--cycle",
            "123",
        ]
    )
    assert rc_live == 0
    assert "UPLOAD COMPLETE" in capsys.readouterr().out
    assert updated == [
        (5001, JamaTestRunStatus.PASSED),
        (5002, JamaTestRunStatus.FAILED),
    ]
