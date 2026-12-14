"""Reconciliation and upload engine for Jama Connect Test Runs."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from datetime import datetime, timezone
from typing import Protocol

from pytest_jama.config import JamaConfig, JamaConfigError
from pytest_jama.models import (
    JamaItem,
    JamaTestRun,
    JamaTestRunStatus,
    TestCaseResult,
    TestOutcome,
    UploadAction,
    UploadSummary,
)


class JamaClientProtocol(Protocol):
    """Minimal Jama client interface required by JamaUploader."""

    def is_test_case_type(self, item_type_id: int) -> bool: ...
    def get_item_by_id(self, item_id: int) -> JamaItem | None: ...
    def get_item_by_document_key(self, document_key: str) -> JamaItem | None: ...
    def get_downstream_related(self, item_id: int) -> list[JamaItem]: ...
    def create_test_cycle(
        self,
        test_plan_id: int,
        name: str,
        *,
        description: str = "",
        start_date: str | None = None,
        end_date: str | None = None,
        test_group_ids: list[int] | None = None,
    ) -> int: ...
    def get_test_runs(self, test_cycle_id: int) -> list[JamaTestRun]: ...
    def update_test_run(
        self,
        test_run_id: int,
        status: JamaTestRunStatus,
        *,
        actual_results: str | None = None,
        duration_ms: int | None = None,
    ) -> None: ...

# Worst-case wins when multiple pytest tests map to the same Jama Test Case.
_STATUS_SEVERITY: dict[JamaTestRunStatus, int] = {
    JamaTestRunStatus.NOT_RUN: 1,
    JamaTestRunStatus.INPROGRESS: 2,
    JamaTestRunStatus.PASSED: 3,
    JamaTestRunStatus.BLOCKED: 4,
    JamaTestRunStatus.FAILED: 5,
}


def map_outcome_to_status(
    outcome: TestOutcome,
    *,
    skip_status: str = "NOT_RUN",
) -> JamaTestRunStatus | None:
    """Map a single pytest TestOutcome to a Jama Test Run status (or None if ignored)."""
    if outcome is TestOutcome.PASSED:
        return JamaTestRunStatus.PASSED
    if outcome in {TestOutcome.FAILED, TestOutcome.ERROR}:
        return JamaTestRunStatus.FAILED
    if outcome is TestOutcome.SKIPPED:
        normalized = skip_status.upper()
        if normalized == "IGNORE":
            return None
        if normalized == "BLOCKED":
            return JamaTestRunStatus.BLOCKED
        return JamaTestRunStatus.NOT_RUN
    return JamaTestRunStatus.NOT_RUN


def aggregate_statuses(statuses: Sequence[JamaTestRunStatus]) -> JamaTestRunStatus:
    """Return the highest-severity status across one or more mapped outcomes."""
    return max(statuses, key=lambda s: _STATUS_SEVERITY[s])


def format_actual_results(results: Sequence[TestCaseResult]) -> str:
    """Format contributing pytest results into a readable Jama actualResults note."""
    lines: list[str] = []
    for res in results:
        entry = f"[{res.outcome.value.upper()}] {res.nodeid} ({res.duration_seconds:.3f}s)"
        if res.message:
            entry += f" - {res.message}"
        lines.append(entry)
        if res.traceback and res.outcome in {TestOutcome.FAILED, TestOutcome.ERROR}:
            snippet = res.traceback.strip().splitlines()
            if len(snippet) > 12:
                snippet = snippet[:12] + ["... (truncated)"]
            lines.extend(f"    {line}" for line in snippet)
    return "\n".join(lines)


class JamaUploader:
    """Resolves pytest Jama markers to Jama Test Cases and uploads results."""

    def __init__(self, client: JamaClientProtocol, config: JamaConfig) -> None:
        self.client = client
        self.config = config
        self._ref_cache: dict[str, list[JamaItem] | None] = {}

    def _resolve_ref(self, ref: str, summary: UploadSummary) -> list[JamaItem]:
        """Resolve a documentKey or numeric item ID to one or more Jama Test Case items."""
        if ref in self._ref_cache:
            return self._ref_cache[ref] or []

        if ref.isdigit():
            item = self.client.get_item_by_id(int(ref))
        else:
            item = self.client.get_item_by_document_key(ref)

        if item is None:
            self._ref_cache[ref] = None
            if ref not in summary.unresolved_refs:
                summary.unresolved_refs.append(ref)
            return []

        if self.client.is_test_case_type(item.item_type_id):
            self._ref_cache[ref] = [item]
            return [item]

        # Otherwise treat as a Requirement (or upstream item) and resolve downstream Test Cases
        downstream = self.client.get_downstream_related(item.id)
        linked_tcs = [d for d in downstream if self.client.is_test_case_type(d.item_type_id)]
        if not linked_tcs:
            self._ref_cache[ref] = []
            if ref not in summary.requirements_without_test_cases:
                summary.requirements_without_test_cases.append(ref)
            return []

        self._ref_cache[ref] = linked_tcs
        return linked_tcs

    def upload(self, results: Sequence[TestCaseResult]) -> UploadSummary:
        """Reconcile test results against Jama Connect and upload (or preview in dry-run)."""
        self.config.validate_for_upload()

        cycle_name = (
            self.config.cycle_name
            or f"pytest run {datetime.now(timezone.utc):%Y-%m-%d %H:%M UTC}"
        )
        summary = UploadSummary(
            dry_run=self.config.dry_run,
            test_cycle_id=self.config.test_cycle_id,
            test_plan_id=self.config.test_plan_id,
            cycle_name=cycle_name if self.config.test_cycle_id is None else None,
        )

        # 1. Resolve all Jama markers and group test results per Jama Test Case ID
        tc_items: dict[int, JamaItem] = {}
        tc_results: dict[int, list[TestCaseResult]] = defaultdict(list)
        tc_source_refs: dict[int, list[str]] = defaultdict(list)

        for res in results:
            if not res.jama_refs:
                continue
            for ref in res.jama_refs:
                resolved_tcs = self._resolve_ref(ref, summary)
                for tc in resolved_tcs:
                    tc_items[tc.id] = tc
                    if res not in tc_results[tc.id]:
                        tc_results[tc.id].append(res)
                    if ref not in tc_source_refs[tc.id]:
                        tc_source_refs[tc.id].append(ref)

        if not tc_results:
            return summary

        # 2. Aggregate outcomes per Test Case
        aggregated: dict[
            int, tuple[JamaTestRunStatus, int, str, list[str]]
        ] = {}
        for tc_id, group in tc_results.items():
            mapped_statuses = [
                s
                for r in group
                if (s := map_outcome_to_status(r.outcome, skip_status=self.config.skip_status))
                is not None
            ]
            if not mapped_statuses:
                continue
            final_status = aggregate_statuses(mapped_statuses)
            total_ms = int(round(sum(r.duration_seconds for r in group) * 1000))
            actual_results = format_actual_results(group)
            contributing = [r.nodeid for r in group]
            aggregated[tc_id] = (final_status, total_ms, actual_results, contributing)

        if not aggregated:
            return summary

        # 3. Resolve or create target Test Cycle
        target_cycle_id = self.config.test_cycle_id
        if target_cycle_id is None:
            if self.config.test_plan_id is None:
                raise JamaConfigError("Either test_cycle_id or test_plan_id must be set.")
            if self.config.dry_run:
                # Dry-run against a Test Plan: show every planned Test Case change without
                # creating a Test Cycle.
                for tc_id, agg in aggregated.items():
                    status, duration_ms, actual_results, contributing = agg
                    tc = tc_items[tc_id]
                    summary.actions.append(
                        UploadAction(
                            source_refs=tc_source_refs[tc_id],
                            test_case_id=tc.id,
                            test_case_key=tc.document_key,
                            test_case_name=tc.name,
                            test_run_id=None,
                            previous_status=None,
                            new_status=status,
                            duration_ms=duration_ms,
                            contributing_tests=contributing,
                            actual_results=actual_results,
                            applied=False,
                        )
                    )
                return summary

            target_cycle_id = self.client.create_test_cycle(
                self.config.test_plan_id,
                cycle_name,
                description="Automated test cycle created by pytest-jama",
                test_group_ids=self.config.test_group_ids or None,
            )
            summary.test_cycle_id = target_cycle_id
            summary.test_cycle_created = True

        # 4. Fetch Test Runs in the target Test Cycle and match by Test Case ID
        test_runs = self.client.get_test_runs(target_cycle_id)
        runs_by_tc_id = {run.test_case_id: run for run in test_runs}

        for tc_id, (status, duration_ms, actual_results, contributing) in aggregated.items():
            tc = tc_items[tc_id]
            run = runs_by_tc_id.get(tc_id)
            if run is None:
                label = f"{tc.document_key} (id={tc.id})" if tc.document_key else str(tc.id)
                summary.unmapped_test_cases.append(label)
                continue

            action = UploadAction(
                source_refs=tc_source_refs[tc_id],
                test_case_id=tc.id,
                test_case_key=tc.document_key,
                test_case_name=tc.name,
                test_run_id=run.id,
                previous_status=run.status,
                new_status=status,
                duration_ms=duration_ms,
                contributing_tests=contributing,
                actual_results=actual_results,
                applied=False,
            )

            if not self.config.dry_run:
                self.client.update_test_run(
                    run.id,
                    status,
                    actual_results=actual_results,
                    duration_ms=duration_ms,
                )
                action.applied = True

            summary.actions.append(action)

        return summary
