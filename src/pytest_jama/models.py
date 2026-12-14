"""Core data models for pytest-jama."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class TestOutcome(str, Enum):
    """Normalized outcome of a pytest test execution."""

    __test__ = False

    PASSED = "passed"
    FAILED = "failed"
    ERROR = "error"
    SKIPPED = "skipped"


class JamaTestRunStatus(str, Enum):
    """Execution status values accepted by Jama Connect Test Runs."""

    PASSED = "PASSED"
    FAILED = "FAILED"
    BLOCKED = "BLOCKED"
    NOT_RUN = "NOT_RUN"
    INPROGRESS = "INPROGRESS"


@dataclass
class StepResult:
    """Execution result for an individual Jama Test Run step (1-based index)."""

    step_index: int
    status: JamaTestRunStatus
    actual_result: str = ""
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "step_index": self.step_index,
            "status": self.status.value,
            "actual_result": self.actual_result,
            "notes": self.notes,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> StepResult:
        return cls(
            step_index=int(data["step_index"]),
            status=JamaTestRunStatus(str(data["status"]).upper()),
            actual_result=str(data.get("actual_result", "")),
            notes=str(data.get("notes", "")),
        )


@dataclass
class TestCaseResult:
    """Single pytest test case result with its associated Jama references."""

    __test__ = False

    nodeid: str
    name: str
    classname: str
    outcome: TestOutcome
    duration_seconds: float = 0.0
    jama_refs: list[str] = field(default_factory=list)
    message: str | None = None
    traceback: str | None = None
    attachments: list[str] = field(default_factory=list)
    steps: list[StepResult] = field(default_factory=list)


@dataclass
class JamaItem:
    """Minimal representation of a Jama Connect item (Requirement, Test Case, etc.)."""

    id: int
    document_key: str
    item_type_id: int
    name: str = ""
    fields: dict[str, Any] = field(default_factory=dict)


@dataclass
class JamaTestRun:
    """Minimal representation of a Jama Connect Test Run inside a Test Cycle."""

    id: int
    test_case_id: int
    status: str | None = None
    name: str = ""
    document_key: str = ""


@dataclass
class UploadAction:
    """Planned or executed update for a single Jama Test Case / Test Run."""

    source_refs: list[str]
    test_case_id: int
    test_case_key: str
    test_case_name: str
    test_run_id: int | None
    previous_status: str | None
    new_status: JamaTestRunStatus
    duration_ms: int
    contributing_tests: list[str]
    actual_results: str = ""
    applied: bool = False
    steps_updated: int = 0
    attachments_uploaded: list[str] = field(default_factory=list)

    @property
    def changed(self) -> bool:
        """Whether the new status differs from the previous status."""
        return self.previous_status != self.new_status.value

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_refs": self.source_refs,
            "test_case_id": self.test_case_id,
            "test_case_key": self.test_case_key,
            "test_case_name": self.test_case_name,
            "test_run_id": self.test_run_id,
            "previous_status": self.previous_status,
            "new_status": self.new_status.value,
            "changed": self.changed,
            "duration_ms": self.duration_ms,
            "contributing_tests": self.contributing_tests,
            "applied": self.applied,
            "steps_updated": self.steps_updated,
            "attachments_uploaded": self.attachments_uploaded,
        }


@dataclass
class UploadSummary:
    """Summary of a live upload or dry-run preview."""

    dry_run: bool = False
    test_cycle_id: int | None = None
    test_cycle_created: bool = False
    test_plan_id: int | None = None
    cycle_name: str | None = None
    actions: list[UploadAction] = field(default_factory=list)
    unresolved_refs: list[str] = field(default_factory=list)
    requirements_without_test_cases: list[str] = field(default_factory=list)
    unmapped_test_cases: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def updated_count(self) -> int:
        return sum(1 for a in self.actions if a.applied)

    @property
    def planned_count(self) -> int:
        return len(self.actions)

    def to_dict(self) -> dict[str, Any]:
        return {
            "dry_run": self.dry_run,
            "test_cycle_id": self.test_cycle_id,
            "test_cycle_created": self.test_cycle_created,
            "test_plan_id": self.test_plan_id,
            "cycle_name": self.cycle_name,
            "planned_count": self.planned_count,
            "updated_count": self.updated_count,
            "actions": [a.to_dict() for a in self.actions],
            "unresolved_refs": self.unresolved_refs,
            "requirements_without_test_cases": self.requirements_without_test_cases,
            "unmapped_test_cases": self.unmapped_test_cases,
            "errors": self.errors,
        }

    def format_report(self) -> str:
        """Render a human-readable summary table of planned or applied changes."""
        lines: list[str] = []
        mode = "DRY-RUN (no changes sent to Jama)" if self.dry_run else "UPLOAD COMPLETE"
        lines.append(f"pytest-jama: {mode}")

        if self.test_cycle_id is not None:
            suffix = " (newly created)" if self.test_cycle_created else ""
            lines.append(f"  Target Test Cycle: {self.test_cycle_id}{suffix}")
        elif self.test_plan_id is not None:
            cycle_label = self.cycle_name or "<auto>"
            lines.append(
                f"  Target Test Plan:  {self.test_plan_id} "
                f"(would create Test Cycle '{cycle_label}')"
            )

        if self.actions:
            headers = ("Requirement / Ref", "Test Case", "Test Run", "Status Change", "Tests")
            rows: list[tuple[str, str, str, str, str]] = []
            for action in self.actions:
                refs = ", ".join(action.source_refs)
                tc = action.test_case_key or str(action.test_case_id)
                run_str = str(action.test_run_id) if action.test_run_id is not None else "<new>"
                prev = action.previous_status or "<new>"
                transition = f"{prev} -> {action.new_status.value}"
                if not action.changed and action.previous_status is not None:
                    transition += " (unchanged)"
                tests_count = str(len(action.contributing_tests))
                rows.append((refs, tc, run_str, transition, tests_count))

            widths = [
                max(len(headers[i]), *(len(row[i]) for row in rows))
                for i in range(len(headers))
            ]

            def _fmt_row(cols: tuple[str, ...]) -> str:
                return "  " + " | ".join(
                    cols[i].ljust(widths[i]) for i in range(len(cols))
                )

            lines.append("")
            lines.append(_fmt_row(headers))
            lines.append("  " + "-+-".join("-" * w for w in widths))
            for row in rows:
                lines.append(_fmt_row(row))
        else:
            lines.append("  No matching Jama Test Runs to update.")

        if self.unresolved_refs:
            lines.append("")
            lines.append(f"  Unresolved Jama references ({len(self.unresolved_refs)}):")
            for ref in self.unresolved_refs:
                lines.append(f"    - {ref}")

        if self.requirements_without_test_cases:
            lines.append("")
            lines.append(
                f"  Requirements with no linked Test Cases "
                f"({len(self.requirements_without_test_cases)}):"
            )
            for ref in self.requirements_without_test_cases:
                lines.append(f"    - {ref}")

        if self.unmapped_test_cases:
            lines.append("")
            lines.append(
                f"  Test Cases not found in target Test Cycle ({len(self.unmapped_test_cases)}):"
            )
            for tc in self.unmapped_test_cases:
                lines.append(f"    - {tc}")

        if self.errors:
            lines.append("")
            lines.append(f"  Errors ({len(self.errors)}):")
            for err in self.errors:
                lines.append(f"    - {err}")

        return "\n".join(lines)
