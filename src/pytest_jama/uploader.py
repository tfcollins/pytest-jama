"""Reconciliation and upload engine for Jama Connect Test Runs."""

from __future__ import annotations

import os
from collections import defaultdict
from collections.abc import Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol

from pytest_jama.config import JamaConfig, JamaConfigError
from pytest_jama.models import (
    JamaItem,
    JamaTestRun,
    JamaTestRunStatus,
    StepResult,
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
    def get_test_run(self, test_run_id: int) -> dict[str, Any]: ...
    def update_test_run(
        self,
        test_run_id: int,
        status: JamaTestRunStatus,
        *,
        actual_results: str | None = None,
        duration_ms: int | None = None,
        test_run_steps: list[dict[str, Any]] | None = None,
        custom_fields: dict[str, Any] | None = None,
    ) -> None: ...
    def upload_attachment(
        self,
        project_id: int,
        file_path: Path | str,
        *,
        description: str = "",
    ) -> int: ...
    def attach_to_test_run(self, test_run_id: int, attachment_id: int) -> None: ...


# Worst-case wins when multiple pytest tests map to the same Jama Test Case.
_STATUS_SEVERITY: dict[JamaTestRunStatus, int] = {
    JamaTestRunStatus.NOT_RUN: 1,
    JamaTestRunStatus.INPROGRESS: 2,
    JamaTestRunStatus.PASSED: 3,
    JamaTestRunStatus.BLOCKED: 4,
    JamaTestRunStatus.FAILED: 5,
}


def collect_build_metadata(env: dict[str, str] | None = None) -> dict[str, str]:
    """Collect CI / git build context from standard environment variables."""
    env_map = dict(os.environ) if env is None else env
    meta: dict[str, str] = {}

    sha = env_map.get("GITHUB_SHA") or env_map.get("CI_COMMIT_SHA") or env_map.get("GIT_COMMIT")
    if sha:
        meta["commit"] = sha[:12]

    branch = (
        env_map.get("GITHUB_REF_NAME")
        or env_map.get("CI_COMMIT_REF_NAME")
        or env_map.get("GIT_BRANCH")
    )
    if branch:
        meta["branch"] = branch

    if env_map.get("GITHUB_SERVER_URL") and env_map.get("GITHUB_REPOSITORY") and env_map.get(
        "GITHUB_RUN_ID"
    ):
        meta["build_url"] = (
            f"{env_map['GITHUB_SERVER_URL']}/{env_map['GITHUB_REPOSITORY']}"
            f"/actions/runs/{env_map['GITHUB_RUN_ID']}"
        )
    elif env_map.get("CI_JOB_URL"):
        meta["build_url"] = env_map["CI_JOB_URL"]
    elif env_map.get("BUILD_URL"):
        meta["build_url"] = env_map["BUILD_URL"]

    return meta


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


def format_actual_results(
    results: Sequence[TestCaseResult],
    *,
    build_metadata: dict[str, str] | None = None,
) -> str:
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

    if build_metadata:
        meta_parts = [f"{k}={v}" for k, v in build_metadata.items()]
        lines.append("")
        lines.append("Build metadata: " + ", ".join(meta_parts))
    return "\n".join(lines)


def merge_test_run_steps(
    existing_steps: list[dict[str, Any]],
    recorded_steps: Sequence[StepResult],
) -> tuple[list[dict[str, Any]], int]:
    """Merge 1-based StepResult records into a Jama Test Run's testRunSteps array."""
    if not existing_steps or not recorded_steps:
        return existing_steps, 0

    by_index: dict[int, list[StepResult]] = defaultdict(list)
    for step in recorded_steps:
        by_index[step.step_index].append(step)

    merged = [dict(s) for s in existing_steps]
    updated = 0
    for step_index, entries in by_index.items():
        pos = step_index - 1
        if pos < 0 or pos >= len(merged):
            continue
        final_status = aggregate_statuses([e.status for e in entries])
        notes_parts = [
            e.actual_result or e.notes for e in entries if (e.actual_result or e.notes)
        ]
        merged[pos]["status"] = final_status.value
        if notes_parts:
            merged[pos]["notes"] = "\n".join(notes_parts)
        updated += 1

    return merged, updated


class JamaUploader:
    """Resolves pytest Jama markers to Jama Test Cases and uploads results."""

    def __init__(self, client: JamaClientProtocol, config: JamaConfig) -> None:
        self.client = client
        self.config = config
        self._ref_cache: dict[str, list[JamaItem] | None] = {}
        self._attachment_cache: dict[str, int] = {}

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

    def _collect_group_attachments(self, group: Sequence[TestCaseResult]) -> list[str]:
        paths: list[str] = []
        seen: set[str] = set()
        for res in group:
            for p in res.attachments:
                if p not in seen:
                    seen.add(p)
                    paths.append(p)
        for p in self.config.attach_junit_paths:
            if p not in seen:
                seen.add(p)
                paths.append(p)
        return paths

    def _upload_and_link_attachments(
        self,
        test_run_id: int,
        attachment_paths: Sequence[str],
        summary: UploadSummary,
    ) -> list[str]:
        if not attachment_paths:
            return []
        if self.config.project_id is None:
            msg = (
                "Cannot upload attachments without a Jama Project ID "
                "(--project / --jama-project / JAMA_PROJECT_ID)."
            )
            if msg not in summary.errors:
                summary.errors.append(msg)
            return []

        uploaded_names: list[str] = []
        for raw_path in attachment_paths:
            path = Path(raw_path)
            cache_key = str(path.resolve()) if path.exists() else raw_path
            if cache_key not in self._attachment_cache:
                att_id = self.client.upload_attachment(self.config.project_id, path)
                self._attachment_cache[cache_key] = att_id
            self.client.attach_to_test_run(test_run_id, self._attachment_cache[cache_key])
            uploaded_names.append(path.name)
        return uploaded_names

    def upload(self, results: Sequence[TestCaseResult]) -> UploadSummary:
        """Reconcile test results against Jama Connect and upload (or preview in dry-run)."""
        self.config.validate_for_upload()

        build_metadata = collect_build_metadata() if self.config.include_build_metadata else {}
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

        # 2. Aggregate outcomes, steps, and attachments per Test Case
        aggregated: dict[
            int,
            tuple[
                JamaTestRunStatus,
                int,
                str,
                list[str],
                list[StepResult],
                list[str],
            ],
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
            actual_results = format_actual_results(group, build_metadata=build_metadata or None)
            contributing = [r.nodeid for r in group]
            steps = [step for r in group for step in r.steps]
            attachments = self._collect_group_attachments(group)
            aggregated[tc_id] = (
                final_status,
                total_ms,
                actual_results,
                contributing,
                steps,
                attachments,
            )

        if not aggregated:
            return summary

        # 3. Resolve or create target Test Cycle
        target_cycle_id = self.config.test_cycle_id
        if target_cycle_id is None:
            if self.config.test_plan_id is None:
                raise JamaConfigError("Either test_cycle_id or test_plan_id must be set.")
            if self.config.dry_run:
                for tc_id, agg in aggregated.items():
                    status, duration_ms, actual_results, contributing, steps, attachments = agg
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
                            steps_updated=len({s.step_index for s in steps}),
                            attachments_uploaded=[Path(p).name for p in attachments],
                        )
                    )
                return summary

            cycle_desc = "Automated test cycle created by pytest-jama"
            if build_metadata:
                meta_str = ", ".join(f"{k}={v}" for k, v in build_metadata.items())
                cycle_desc = f"{cycle_desc} ({meta_str})"

            target_cycle_id = self.client.create_test_cycle(
                self.config.test_plan_id,
                cycle_name,
                description=cycle_desc,
                test_group_ids=self.config.test_group_ids or None,
            )
            summary.test_cycle_id = target_cycle_id
            summary.test_cycle_created = True

        # 4. Fetch Test Runs in the target Test Cycle and match by Test Case ID
        test_runs = self.client.get_test_runs(target_cycle_id)
        runs_by_tc_id = {run.test_case_id: run for run in test_runs}

        for tc_id, agg in aggregated.items():
            status, duration_ms, actual_results, contributing, steps, attachments = agg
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
                steps_updated=len({s.step_index for s in steps}),
                attachments_uploaded=(
                    [Path(p).name for p in attachments] if self.config.dry_run else []
                ),
            )

            if not self.config.dry_run:
                merged_steps: list[dict[str, Any]] | None = None
                if steps:
                    raw_run = self.client.get_test_run(run.id)
                    existing_steps = (raw_run.get("fields", {}) or {}).get("testRunSteps") or []
                    if isinstance(existing_steps, list) and existing_steps:
                        merged_steps, updated_count = merge_test_run_steps(existing_steps, steps)
                        action.steps_updated = updated_count

                self.client.update_test_run(
                    run.id,
                    status,
                    actual_results=actual_results,
                    duration_ms=duration_ms,
                    test_run_steps=merged_steps,
                    custom_fields=self.config.custom_fields or None,
                )
                action.applied = True
                action.attachments_uploaded = self._upload_and_link_attachments(
                    run.id,
                    attachments,
                    summary,
                )

            summary.actions.append(action)

        return summary
