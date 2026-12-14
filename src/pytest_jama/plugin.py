"""Pytest plugin for Jama Connect requirement markers, JUnit XML properties, and live uploads."""

from __future__ import annotations

import json
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

from pytest_jama.client import JamaAPIError, JamaClient
from pytest_jama.config import JamaConfig, JamaConfigError
from pytest_jama.models import (
    JamaTestRunStatus,
    StepResult,
    TestCaseResult,
    TestOutcome,
    UploadSummary,
)
from pytest_jama.uploader import JamaUploader

JAMA_PLUGIN_KEY = "_pytest_jama_plugin"


def extract_item_jama_refs(item: pytest.Item) -> list[str]:
    """Extract ordered, deduplicated Jama references from all @pytest.mark.jama markers."""
    refs: list[str] = []
    seen: set[str] = set()

    for marker in item.iter_markers(name="jama"):
        for arg in marker.args:
            raw_items = arg if isinstance(arg, (list, tuple, set)) else [arg]
            for raw in raw_items:
                for part in str(raw).split(","):
                    cleaned = part.strip()
                    if cleaned and cleaned not in seen:
                        seen.add(cleaned)
                        refs.append(cleaned)
    return refs


def pytest_addoption(parser: pytest.Parser) -> None:
    """Register CLI flags and ini options for pytest-jama."""
    group = parser.getgroup("jama", "Jama Connect traceability and test result uploads")
    group.addoption(
        "--jama-upload",
        action="store_true",
        default=False,
        help="Upload test results to Jama Connect after the test session completes.",
    )
    group.addoption(
        "--jama-dry-run",
        action="store_true",
        default=False,
        help="Preview which Jama requirements and Test Runs will change without modifying Jama.",
    )
    group.addoption(
        "--jama-url",
        action="store",
        default=None,
        help="Jama Connect base URL (e.g. https://company.jamacloud.com). Env: JAMA_URL.",
    )
    group.addoption(
        "--jama-client-id",
        action="store",
        default=None,
        help="Jama OAuth2 Client ID. Env: JAMA_CLIENT_ID.",
    )
    group.addoption(
        "--jama-client-secret",
        action="store",
        default=None,
        help="Jama OAuth2 Client Secret. Env: JAMA_CLIENT_SECRET.",
    )
    group.addoption(
        "--jama-username",
        action="store",
        default=None,
        help="Jama Basic Auth username. Env: JAMA_USERNAME.",
    )
    group.addoption(
        "--jama-password",
        action="store",
        default=None,
        help="Jama Basic Auth password. Env: JAMA_PASSWORD.",
    )
    group.addoption(
        "--jama-project",
        action="store",
        default=None,
        help="Optional Jama Project ID to scope documentKey lookups. Env: JAMA_PROJECT_ID.",
    )
    group.addoption(
        "--jama-plan",
        action="store",
        default=None,
        help="Target Jama Test Plan ID (creates a new Test Cycle). Env: JAMA_TEST_PLAN_ID.",
    )
    group.addoption(
        "--jama-cycle",
        action="store",
        default=None,
        help="Target existing Jama Test Cycle ID to update. Env: JAMA_TEST_CYCLE_ID.",
    )
    group.addoption(
        "--jama-cycle-name",
        action="store",
        default=None,
        help="Name for newly created Test Cycle (when using --jama-plan). Env: JAMA_CYCLE_NAME.",
    )
    group.addoption(
        "--jama-test-group",
        action="append",
        default=None,
        dest="jama_test_groups",
        help="Test Group ID(s) to include when creating a Test Cycle (repeatable).",
    )
    group.addoption(
        "--jama-skip-status",
        action="store",
        default=None,
        choices=["NOT_RUN", "BLOCKED", "IGNORE"],
        help="How to map skipped pytest tests in Jama (default: NOT_RUN). Env: JAMA_SKIP_STATUS.",
    )
    group.addoption(
        "--jama-no-verify-ssl",
        action="store_true",
        default=False,
        help="Disable SSL certificate verification for self-hosted Jama instances.",
    )
    group.addoption(
        "--jama-field",
        action="append",
        default=None,
        dest="jama_fields",
        help="Custom Jama Test Run field as key=value (repeatable). Env: JAMA_CUSTOM_FIELDS.",
    )
    group.addoption(
        "--jama-no-build-metadata",
        action="store_true",
        default=False,
        help="Disable automatic git/CI build metadata in Test Run actualResults and cycles.",
    )
    group.addoption(
        "--jama-attach-junit",
        action="store_true",
        default=False,
        help=(
            "Attach the generated --junitxml file to updated Jama Test Runs "
            "(requires --jama-project)."
        ),
    )

    parser.addini("jama_url", "Jama Connect base URL", default="")
    parser.addini("jama_project", "Optional Jama Project ID", default="")
    parser.addini("jama_plan", "Target Jama Test Plan ID", default="")
    parser.addini("jama_cycle", "Target Jama Test Cycle ID", default="")
    parser.addini("jama_cycle_name", "Name for newly created Jama Test Cycle", default="")
    parser.addini("jama_test_groups", "Comma-separated Jama Test Group IDs", default="")
    parser.addini("jama_skip_status", "Jama status for skipped tests", default="NOT_RUN")
    parser.addini("jama_verify_ssl", "Verify SSL certificates for Jama API", default="true")
    parser.addini("jama_custom_fields", "Custom Jama Test Run fields (JSON or k=v,...)", default="")
    parser.addini("jama_include_build_metadata", "Include git/CI build metadata", default="true")


def _build_config_from_pytest(config: pytest.Config) -> JamaConfig:
    attach_junit_paths: list[str] = []
    if config.getoption("jama_attach_junit"):
        xmlpath = config.getoption("xmlpath", default=None)
        if xmlpath:
            attach_junit_paths.append(str(xmlpath))

    cli_values: dict[str, Any] = {
        "url": config.getoption("jama_url"),
        "client_id": config.getoption("jama_client_id"),
        "client_secret": config.getoption("jama_client_secret"),
        "username": config.getoption("jama_username"),
        "password": config.getoption("jama_password"),
        "project_id": config.getoption("jama_project"),
        "test_plan_id": config.getoption("jama_plan"),
        "test_cycle_id": config.getoption("jama_cycle"),
        "cycle_name": config.getoption("jama_cycle_name"),
        "test_group_ids": config.getoption("jama_test_groups"),
        "skip_status": config.getoption("jama_skip_status"),
        "no_verify_ssl": config.getoption("jama_no_verify_ssl"),
        "dry_run": config.getoption("jama_dry_run"),
        "custom_fields": config.getoption("jama_fields"),
        "no_build_metadata": config.getoption("jama_no_build_metadata"),
        "attach_junit_paths": attach_junit_paths,
    }
    ini_values: dict[str, Any] = {
        "jama_url": config.getini("jama_url"),
        "jama_project": config.getini("jama_project"),
        "jama_plan": config.getini("jama_plan"),
        "jama_cycle": config.getini("jama_cycle"),
        "jama_cycle_name": config.getini("jama_cycle_name"),
        "jama_test_groups": config.getini("jama_test_groups"),
        "jama_skip_status": config.getini("jama_skip_status"),
        "jama_verify_ssl": config.getini("jama_verify_ssl"),
        "jama_custom_fields": config.getini("jama_custom_fields"),
        "jama_include_build_metadata": config.getini("jama_include_build_metadata"),
    }
    return JamaConfig.from_sources(cli=cli_values, ini=ini_values)


class JamaStepRecorder:
    """Fixture helper for recording step-level results inside a pytest test."""

    def __init__(self, item: pytest.Item) -> None:
        self._item = item
        self.steps: list[StepResult] = []

    def record(
        self,
        step_index: int,
        status: JamaTestRunStatus | str,
        *,
        actual: str = "",
        notes: str = "",
    ) -> StepResult:
        """Record an explicit result for a 1-based Jama Test Run step."""
        normalized = (
            status if isinstance(status, JamaTestRunStatus) else JamaTestRunStatus(status.upper())
        )
        step = StepResult(
            step_index=step_index,
            status=normalized,
            actual_result=actual,
            notes=notes,
        )
        self.steps.append(step)
        self._item.user_properties.append(("jama_step", json.dumps(step.to_dict())))
        return step

    @contextmanager
    def __call__(
        self,
        step_index: int,
        *,
        actual: str = "",
        notes: str = "",
    ) -> Generator[None, None, None]:
        """Context manager that marks a step PASSED on success or FAILED on exception."""
        try:
            yield
        except Exception as exc:
            err_msg = f"{type(exc).__name__}: {exc}"
            combined_actual = f"{actual} ({err_msg})" if actual else err_msg
            self.record(step_index, JamaTestRunStatus.FAILED, actual=combined_actual, notes=notes)
            raise
        else:
            self.record(step_index, JamaTestRunStatus.PASSED, actual=actual, notes=notes)


@pytest.fixture
def jama_attach(request: pytest.FixtureRequest):
    """Fixture to attach files (logs, screenshots, waveforms) to a Jama Test Run."""

    def _attach(file_path: Path | str) -> Path:
        resolved = Path(file_path)
        request.node.user_properties.append(("jama_attachment", str(resolved)))
        return resolved

    return _attach


@pytest.fixture
def jama_step(request: pytest.FixtureRequest) -> JamaStepRecorder:
    """Fixture to record step-level execution results for a Jama Test Run."""
    return JamaStepRecorder(request.node)


class JamaPytestPlugin:
    """Session-scoped state manager for pytest-jama hooks."""

    def __init__(self, config: pytest.Config) -> None:
        self.pytest_config = config
        self.results: dict[str, TestCaseResult] = {}
        self.summary: UploadSummary | None = None
        self.upload_error: str | None = None

    def pytest_collection_modifyitems(
        self,
        session: pytest.Session,
        config: pytest.Config,
        items: list[pytest.Item],
    ) -> None:
        """Record @pytest.mark.jama refs onto item.user_properties for JUnit XML output."""
        for item in items:
            refs = extract_item_jama_refs(item)
            existing = {
                val for key, val in item.user_properties if key == "jama"
            }
            for ref in refs:
                if ref not in existing:
                    item.user_properties.append(("jama", ref))
                    existing.add(ref)

    @pytest.hookimpl(hookwrapper=True)
    def pytest_runtest_makereport(self, item: pytest.Item, call: pytest.CallInfo[Any]):
        outcome_wrapper = yield
        report: pytest.TestReport = outcome_wrapper.get_result()

        refs = extract_item_jama_refs(item)
        if not refs:
            return

        nodeid = item.nodeid
        classname = str(item.parent.nodeid) if item.parent is not None else ""
        attachments = [
            str(val) for key, val in item.user_properties if key == "jama_attachment"
        ]
        steps: list[StepResult] = []
        for key, val in item.user_properties:
            if key == "jama_step":
                try:
                    steps.append(StepResult.from_dict(json.loads(str(val))))
                except (json.JSONDecodeError, KeyError, ValueError):
                    continue

        if report.when == "setup":
            if report.failed:
                self.results[nodeid] = TestCaseResult(
                    nodeid=nodeid,
                    name=item.name,
                    classname=classname,
                    outcome=TestOutcome.ERROR,
                    duration_seconds=float(report.duration),
                    jama_refs=refs,
                    message=self._extract_message(report),
                    traceback=report.longreprtext or None,
                    attachments=attachments,
                    steps=steps,
                )
            elif report.skipped:
                self.results[nodeid] = TestCaseResult(
                    nodeid=nodeid,
                    name=item.name,
                    classname=classname,
                    outcome=TestOutcome.SKIPPED,
                    duration_seconds=float(report.duration),
                    jama_refs=refs,
                    message=self._extract_message(report),
                    attachments=attachments,
                    steps=steps,
                )
        elif report.when == "call":
            if report.passed:
                outcome = TestOutcome.PASSED
            elif report.failed:
                outcome = TestOutcome.FAILED
            else:
                outcome = TestOutcome.SKIPPED
            message = self._extract_message(report) if outcome is not TestOutcome.PASSED else None
            traceback = report.longreprtext or None if outcome is TestOutcome.FAILED else None
            self.results[nodeid] = TestCaseResult(
                nodeid=nodeid,
                name=item.name,
                classname=classname,
                outcome=outcome,
                duration_seconds=float(report.duration),
                jama_refs=refs,
                message=message,
                traceback=traceback,
                attachments=attachments,
                steps=steps,
            )
        elif report.when == "teardown" and report.failed:
            existing = self.results.get(nodeid)
            if existing is None or existing.outcome is TestOutcome.PASSED:
                self.results[nodeid] = TestCaseResult(
                    nodeid=nodeid,
                    name=item.name,
                    classname=classname,
                    outcome=TestOutcome.ERROR,
                    duration_seconds=float(report.duration),
                    jama_refs=refs,
                    message=self._extract_message(report),
                    traceback=report.longreprtext or None,
                    attachments=attachments,
                    steps=steps,
                )

    @staticmethod
    def _extract_message(report: pytest.TestReport) -> str | None:
        if report.longrepr is None:
            return None
        if isinstance(report.longrepr, tuple) and len(report.longrepr) >= 3:
            return str(report.longrepr[2])
        text = report.longreprtext
        if not text:
            return None
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        return lines[-1] if lines else None

    def pytest_sessionfinish(self, session: pytest.Session, exitstatus: int) -> None:
        should_upload = bool(
            self.pytest_config.getoption("jama_upload")
            or self.pytest_config.getoption("jama_dry_run")
        )
        if not should_upload or self.pytest_config.getoption("collectonly", default=False):
            return

        if not self.results:
            self.summary = UploadSummary(dry_run=bool(self.pytest_config.getoption("jama_dry_run")))
            return

        try:
            jama_config = _build_config_from_pytest(self.pytest_config)
            jama_config.validate_for_upload()
            with JamaClient(jama_config) as client:
                uploader = JamaUploader(client, jama_config)
                self.summary = uploader.upload(list(self.results.values()))
        except (JamaConfigError, JamaAPIError) as exc:
            self.upload_error = str(exc)

    def pytest_terminal_summary(
        self,
        terminalreporter: pytest.TerminalReporter,
        exitstatus: int,
        config: pytest.Config,
    ) -> None:
        if self.upload_error:
            terminalreporter.section("Jama Connect upload", sep="=", red=True)
            terminalreporter.write_line(f"ERROR: {self.upload_error}")
            return

        if self.summary is not None:
            title = "Jama Connect dry-run" if self.summary.dry_run else "Jama Connect upload"
            terminalreporter.section(title, sep="=")
            for line in self.summary.format_report().splitlines():
                terminalreporter.write_line(line)


def pytest_configure(config: pytest.Config) -> None:
    """Register the `jama` marker and attach the session plugin."""
    config.addinivalue_line(
        "markers",
        "jama(*ids): link test to one or more Jama Connect requirement or test case IDs/keys.",
    )
    plugin = JamaPytestPlugin(config)
    config.pluginmanager.register(plugin, name="pytest_jama_runtime")
    setattr(config, JAMA_PLUGIN_KEY, plugin)
