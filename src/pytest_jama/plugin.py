"""Pytest plugin for Jama Connect requirement markers, JUnit XML properties, and live uploads."""

from __future__ import annotations

from typing import Any

import pytest

from pytest_jama.client import JamaAPIError, JamaClient
from pytest_jama.config import JamaConfig, JamaConfigError
from pytest_jama.models import TestCaseResult, TestOutcome, UploadSummary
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

    parser.addini("jama_url", "Jama Connect base URL", default="")
    parser.addini("jama_project", "Optional Jama Project ID", default="")
    parser.addini("jama_plan", "Target Jama Test Plan ID", default="")
    parser.addini("jama_cycle", "Target Jama Test Cycle ID", default="")
    parser.addini("jama_cycle_name", "Name for newly created Jama Test Cycle", default="")
    parser.addini("jama_test_groups", "Comma-separated Jama Test Group IDs", default="")
    parser.addini("jama_skip_status", "Jama status for skipped tests", default="NOT_RUN")
    parser.addini("jama_verify_ssl", "Verify SSL certificates for Jama API", default="true")


def _build_config_from_pytest(config: pytest.Config) -> JamaConfig:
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
    }
    return JamaConfig.from_sources(cli=cli_values, ini=ini_values)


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
