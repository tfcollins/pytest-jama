"""Requirement coverage and traceability matrix computation for Jama Connect."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

from pytest_jama.models import JamaItem, TestCaseResult

_EXCLUDED_TYPE_KEYS = frozenset({"TC", "FLD", "SET", "TXT", "DEF", "ATT", "CMP", "TR", "TP", "TCY"})


class CoverageClientProtocol(Protocol):
    """Minimal Jama client interface required for requirement coverage reports."""

    def get_item_types(self) -> dict[int, dict[str, Any]]: ...
    def get_project_items(
        self,
        project_id: int,
        *,
        item_type_ids: list[int] | None = None,
    ) -> list[JamaItem]: ...


@dataclass
class CoverageReport:
    """Requirement traceability coverage report."""

    project_id: int
    total_requirements: int
    covered_requirements: list[JamaItem] = field(default_factory=list)
    uncovered_requirements: list[JamaItem] = field(default_factory=list)
    orphan_refs: list[str] = field(default_factory=list)
    mapping: dict[str, list[str]] = field(default_factory=dict)

    @property
    def covered_count(self) -> int:
        return len(self.covered_requirements)

    @property
    def uncovered_count(self) -> int:
        return len(self.uncovered_requirements)

    @property
    def coverage_percent(self) -> float:
        if self.total_requirements == 0:
            return 100.0
        return round((self.covered_count / self.total_requirements) * 100.0, 2)

    def to_dict(self) -> dict[str, Any]:
        return {
            "project_id": self.project_id,
            "total_requirements": self.total_requirements,
            "covered_count": self.covered_count,
            "uncovered_count": self.uncovered_count,
            "coverage_percent": self.coverage_percent,
            "covered_requirements": [
                {
                    "id": item.id,
                    "document_key": item.document_key,
                    "name": item.name,
                    "tests": self.mapping.get(item.document_key, []),
                }
                for item in self.covered_requirements
            ],
            "uncovered_requirements": [
                {
                    "id": item.id,
                    "document_key": item.document_key,
                    "name": item.name,
                }
                for item in self.uncovered_requirements
            ],
            "orphan_refs": self.orphan_refs,
        }

    def format_table(self) -> str:
        lines = [
            f"Jama Requirement Coverage (Project {self.project_id}): "
            f"{self.covered_count}/{self.total_requirements} ({self.coverage_percent:.1f}%)"
        ]
        if self.uncovered_requirements:
            lines.append("")
            lines.append(f"  Uncovered Requirements ({self.uncovered_count}):")
            for item in self.uncovered_requirements:
                label = f"{item.document_key} - {item.name}" if item.name else item.document_key
                lines.append(f"    - {label}")
        if self.orphan_refs:
            lines.append("")
            lines.append(
                f"  Orphan / Unmatched Test References ({len(self.orphan_refs)}):"
            )
            for ref in self.orphan_refs:
                lines.append(f"    - {ref}")
        return "\n".join(lines)

    def format_markdown(self) -> str:
        lines = [
            f"## Jama Requirement Coverage (Project `{self.project_id}`)",
            "",
            f"- **Coverage:** **{self.coverage_percent:.1f}%** "
            f"({self.covered_count} / {self.total_requirements})",
            f"- **Uncovered Requirements:** {self.uncovered_count}",
            f"- **Orphan References:** {len(self.orphan_refs)}",
        ]
        if self.covered_requirements:
            lines.extend(
                [
                    "",
                    "### Covered Requirements",
                    "",
                    "| Key | Name | Tests |",
                    "| --- | --- | --- |",
                ]
            )
            for item in self.covered_requirements:
                tests = ", ".join(f"`{t}`" for t in self.mapping.get(item.document_key, []))
                lines.append(f"| `{item.document_key}` | {item.name} | {tests} |")
        if self.uncovered_requirements:
            lines.extend(["", "### Uncovered Requirements", "", "| Key | Name |", "| --- | --- |"])
            for item in self.uncovered_requirements:
                lines.append(f"| `{item.document_key}` | {item.name} |")
        if self.orphan_refs:
            lines.extend(["", "### Orphan / Unmatched References", ""])
            for ref in self.orphan_refs:
                lines.append(f"- `{ref}`")
        return "\n".join(lines)


def _select_requirement_type_ids(
    item_types: dict[int, dict[str, Any]],
    item_type_keys: Sequence[str] | None,
) -> list[int]:
    if item_type_keys:
        wanted = {k.strip().upper() for k in item_type_keys if k.strip()}
        return [
            type_id
            for type_id, info in item_types.items()
            if str(info.get("typeKey", "")).upper() in wanted
        ]

    selected: list[int] = []
    for type_id, info in item_types.items():
        category = str(info.get("category", "")).upper()
        type_key = str(info.get("typeKey", "")).upper()
        if category == "TEST_CASE" or type_key in _EXCLUDED_TYPE_KEYS:
            continue
        if category in {"CORE", ""}:
            selected.append(type_id)
    return selected


def compute_coverage(
    client: CoverageClientProtocol,
    project_id: int,
    results: Sequence[TestCaseResult],
    *,
    item_type_keys: Sequence[str] | None = None,
) -> CoverageReport:
    """Compare Jama project requirements against test results to compute coverage."""
    item_types = client.get_item_types()
    req_type_ids = _select_requirement_type_ids(item_types, item_type_keys)
    requirements = client.get_project_items(project_id, item_type_ids=req_type_ids or None)

    req_by_key = {item.document_key.upper(): item for item in requirements if item.document_key}
    req_by_id = {str(item.id): item for item in requirements}

    mapping: dict[str, list[str]] = defaultdict(list)
    orphan_refs: list[str] = []
    seen_orphans: set[str] = set()

    for res in results:
        for ref in res.jama_refs:
            matched = req_by_key.get(ref.upper()) or req_by_id.get(ref)
            if matched is None:
                if ref not in seen_orphans:
                    seen_orphans.add(ref)
                    orphan_refs.append(ref)
                continue
            key = matched.document_key or str(matched.id)
            if res.nodeid not in mapping[key]:
                mapping[key].append(res.nodeid)

    covered: list[JamaItem] = []
    uncovered: list[JamaItem] = []
    for req in requirements:
        key = req.document_key or str(req.id)
        if key in mapping:
            covered.append(req)
        else:
            uncovered.append(req)

    return CoverageReport(
        project_id=project_id,
        total_requirements=len(requirements),
        covered_requirements=covered,
        uncovered_requirements=uncovered,
        orphan_refs=orphan_refs,
        mapping=dict(mapping),
    )
