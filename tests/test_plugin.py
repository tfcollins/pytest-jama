"""Integration tests for the pytest-jama plugin using pytester."""

from __future__ import annotations

import xml.etree.ElementTree as ET

import pytest

from pytest_jama.models import JamaItem, JamaTestRun, JamaTestRunStatus


def test_marker_registration_and_junitxml_properties(pytester: pytest.Pytester):
    pytester.makepyfile(
        """
        import pytest

        @pytest.mark.jama("PROJ-REQ-101")
        def test_single_req():
            assert True

        @pytest.mark.jama("PROJ-REQ-200")
        class TestGroup:
            @pytest.mark.jama("PROJ-TC-301", 4040)
            @pytest.mark.parametrize("x", [1, 2])
            def test_param(self, x):
                assert x > 0
        """
    )

    xml_path = pytester.path / "junit.xml"
    result = pytester.runpytest("--strict-markers", f"--junitxml={xml_path}")
    result.assert_outcomes(passed=3)

    tree = ET.parse(xml_path)
    testcases = {tc.attrib["name"]: tc for tc in tree.iter("testcase")}

    def _props(name: str) -> list[str]:
        props = testcases[name].find("properties")
        assert props is not None
        return [p.attrib["value"] for p in props.findall("property") if p.attrib["name"] == "jama"]

    assert _props("test_single_req") == ["PROJ-REQ-101"]
    assert set(_props("test_param[1]")) == {"PROJ-REQ-200", "PROJ-TC-301", "4040"}
    assert set(_props("test_param[2]")) == {"PROJ-REQ-200", "PROJ-TC-301", "4040"}


def test_live_dry_run_and_upload_hooks(
    pytester: pytest.Pytester,
    monkeypatch: pytest.MonkeyPatch,
):
    updated: list[tuple[int, JamaTestRunStatus]] = []

    class StubClient:
        def __init__(self, config):
            self.config = config

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

        def is_test_case_type(self, item_type_id: int) -> bool:
            return item_type_id == 26

        def get_item_by_document_key(self, key: str):
            if key == "PROJ-REQ-101":
                return JamaItem(id=10, document_key=key, item_type_id=24, name="Req 101")
            return None

        def get_downstream_related(self, item_id: int):
            return [JamaItem(id=20, document_key="PROJ-TC-201", item_type_id=26, name="TC 201")]

        def get_test_runs(self, cycle_id: int):
            return [JamaTestRun(id=5001, test_case_id=20, status="NOT_RUN", name="Run 201")]

        def update_test_run(self, test_run_id: int, status: JamaTestRunStatus, **kwargs):
            updated.append((test_run_id, status))

    monkeypatch.setattr("pytest_jama.plugin.JamaClient", StubClient)

    pytester.makepyfile(
        """
        import pytest

        @pytest.mark.jama("PROJ-REQ-101")
        def test_ok():
            assert True
        """
    )

    # 1. Dry-run should preview status transition without mutating Jama
    dry_result = pytester.runpytest(
        "--jama-dry-run",
        "--jama-url",
        "https://example.jamacloud.com",
        "--jama-client-id",
        "cid",
        "--jama-client-secret",
        "csecret",
        "--jama-cycle",
        "123",
    )
    dry_result.assert_outcomes(passed=1)
    dry_output = dry_result.stdout.str()
    assert "DRY-RUN" in dry_output
    assert "PROJ-REQ-101" in dry_output
    assert "NOT_RUN -> PASSED" in dry_output
    assert updated == []

    # 2. Live upload should call update_test_run
    live_result = pytester.runpytest(
        "--jama-upload",
        "--jama-url",
        "https://example.jamacloud.com",
        "--jama-client-id",
        "cid",
        "--jama-client-secret",
        "csecret",
        "--jama-cycle",
        "123",
    )
    live_result.assert_outcomes(passed=1)
    assert "UPLOAD COMPLETE" in live_result.stdout.str()
    assert updated == [(5001, JamaTestRunStatus.PASSED)]


def test_jama_attach_and_jama_step_fixtures_emit_junit_properties(pytester: pytest.Pytester):
    from pytest_jama.junit import parse_junit_xml_file

    pytester.makepyfile(
        """
        import pytest

        @pytest.mark.jama("PROJ-REQ-101")
        def test_with_steps_and_attachment(tmp_path, jama_attach, jama_step):
            log = tmp_path / "capture.log"
            log.write_text("signal locked")
            jama_attach(log)

            with jama_step(1, actual="PLL locked"):
                assert True

            jama_step.record(2, "PASSED", actual="3.30V")
        """
    )

    xml_path = pytester.path / "junit.xml"
    result = pytester.runpytest(f"--junitxml={xml_path}")
    result.assert_outcomes(passed=1)

    parsed = parse_junit_xml_file(xml_path)
    assert len(parsed) == 1
    tc = parsed[0]
    assert tc.jama_refs == ["PROJ-REQ-101"]
    assert len(tc.attachments) == 1
    assert tc.attachments[0].endswith("capture.log")
    assert len(tc.steps) == 2
    assert tc.steps[0].step_index == 1
    assert tc.steps[0].status is JamaTestRunStatus.PASSED
    assert tc.steps[0].actual_result == "PLL locked"
    assert tc.steps[1].step_index == 2
    assert tc.steps[1].actual_result == "3.30V"
