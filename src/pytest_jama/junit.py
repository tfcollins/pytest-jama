"""JUnit XML report parser for extracting pytest results and Jama markers."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING

from defusedxml import ElementTree as DefusedET

from pytest_jama.models import TestCaseResult, TestOutcome

if TYPE_CHECKING:
    from xml.etree.ElementTree import Element  # nosec B405


class JUnitParseError(ValueError):
    """Raised when a JUnit XML file cannot be read or parsed."""


def _parse_float(value: str | None) -> float:
    if not value:
        return 0.0
    try:
        return float(value)
    except ValueError:
        return 0.0


def _extract_jama_refs(testcase_elem: Element, property_name: str = "jama") -> list[str]:
    """Extract ordered, deduplicated Jama references from <properties>."""
    refs: list[str] = []
    seen: set[str] = set()
    props_elem = testcase_elem.find("properties")
    if props_elem is None:
        return refs

    for prop in props_elem.findall("property"):
        if prop.attrib.get("name") != property_name:
            continue
        raw_value = prop.attrib.get("value", "")
        for part in raw_value.split(","):
            cleaned = part.strip()
            if cleaned and cleaned not in seen:
                seen.add(cleaned)
                refs.append(cleaned)
    return refs


def _parse_testcase(elem: Element, property_name: str = "jama") -> TestCaseResult:
    classname = elem.attrib.get("classname", "")
    name = elem.attrib.get("name", "")
    nodeid = f"{classname}::{name}" if classname else name
    duration = _parse_float(elem.attrib.get("time"))
    jama_refs = _extract_jama_refs(elem, property_name=property_name)

    failure = elem.find("failure")
    error = elem.find("error")
    skipped = elem.find("skipped")

    if failure is not None:
        outcome = TestOutcome.FAILED
        message = failure.attrib.get("message")
        traceback = (failure.text or "").strip() or None
    elif error is not None:
        outcome = TestOutcome.ERROR
        message = error.attrib.get("message")
        traceback = (error.text or "").strip() or None
    elif skipped is not None:
        outcome = TestOutcome.SKIPPED
        message = skipped.attrib.get("message")
        traceback = (skipped.text or "").strip() or None
    else:
        outcome = TestOutcome.PASSED
        message = None
        traceback = None

    return TestCaseResult(
        nodeid=nodeid,
        name=name,
        classname=classname,
        outcome=outcome,
        duration_seconds=duration,
        jama_refs=jama_refs,
        message=message,
        traceback=traceback,
    )


def parse_junit_xml_file(path: Path | str, *, property_name: str = "jama") -> list[TestCaseResult]:
    """Parse a single JUnit XML file into a list of TestCaseResult objects."""
    file_path = Path(path)
    if not file_path.is_file():
        raise JUnitParseError(f"JUnit XML file not found: {file_path}")

    try:
        tree = DefusedET.parse(file_path)
    except DefusedET.ParseError as exc:
        raise JUnitParseError(f"Failed to parse JUnit XML '{file_path}': {exc}") from exc

    root = tree.getroot()
    if root is None:
        raise JUnitParseError(f"Empty JUnit XML document: '{file_path}'")
    results: list[TestCaseResult] = []

    if root.tag == "testsuite":
        suites = [root]
    elif root.tag == "testsuites":
        suites = list(root.findall("testsuite"))
    else:
        raise JUnitParseError(
            f"Unexpected JUnit XML root tag <{root.tag}> in '{file_path}'. "
            "Expected <testsuite> or <testsuites>."
        )

    for suite in suites:
        for tc in suite.findall("testcase"):
            results.append(_parse_testcase(tc, property_name=property_name))

    return results


def parse_junit_xml(
    paths: Sequence[Path | str],
    *,
    property_name: str = "jama",
) -> list[TestCaseResult]:
    """Parse and combine one or more JUnit XML files."""
    combined: list[TestCaseResult] = []
    for path in paths:
        combined.extend(parse_junit_xml_file(path, property_name=property_name))
    return combined
