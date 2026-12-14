"""Unit tests for JUnit XML parsing."""

from __future__ import annotations

from pathlib import Path

import pytest

from pytest_jama.junit import JUnitParseError, parse_junit_xml, parse_junit_xml_file
from pytest_jama.models import TestOutcome

SAMPLE_JUNIT = """<?xml version="1.0" encoding="utf-8"?>
<testsuites>
  <testsuite name="pytest" tests="4" failures="1" errors="1" skipped="1">
    <testcase classname="tests.test_boot" name="test_power_on" time="0.125">
      <properties>
        <property name="jama" value="PROJ-REQ-101"/>
        <property name="jama" value="PROJ-TC-201"/>
      </properties>
    </testcase>
    <testcase classname="tests.test_boot" name="test_voltage" time="0.250">
      <properties>
        <property name="jama" value="PROJ-REQ-102, PROJ-REQ-103"/>
      </properties>
      <failure message="AssertionError: voltage out of range">assert 2.9 &gt;= 3.2</failure>
    </testcase>
    <testcase classname="tests.test_boot" name="test_setup_boom" time="0.010">
      <properties>
        <property name="jama" value="PROJ-REQ-104"/>
      </properties>
      <error message="RuntimeError: fixture failed">fixture traceback</error>
    </testcase>
    <testcase classname="tests.test_boot" name="test_skipped_hw" time="0.001">
      <properties>
        <property name="jama" value="PROJ-REQ-105"/>
      </properties>
      <skipped message="board offline"/>
    </testcase>
    <testcase classname="tests.test_misc" name="test_unmarked" time="0.005"/>
  </testsuite>
</testsuites>
"""


def test_parse_junit_xml_extracts_outcomes_and_markers(tmp_path: Path):
    xml_file = tmp_path / "report.xml"
    xml_file.write_text(SAMPLE_JUNIT, encoding="utf-8")

    results = parse_junit_xml_file(xml_file)
    assert len(results) == 5

    r0, r1, r2, r3, r4 = results
    assert r0.outcome is TestOutcome.PASSED
    assert r0.jama_refs == ["PROJ-REQ-101", "PROJ-TC-201"]
    assert r0.duration_seconds == pytest.approx(0.125)

    assert r1.outcome is TestOutcome.FAILED
    assert r1.jama_refs == ["PROJ-REQ-102", "PROJ-REQ-103"]
    assert r1.message == "AssertionError: voltage out of range"
    assert "assert 2.9 >= 3.2" in (r1.traceback or "")

    assert r2.outcome is TestOutcome.ERROR
    assert r2.jama_refs == ["PROJ-REQ-104"]

    assert r3.outcome is TestOutcome.SKIPPED
    assert r3.jama_refs == ["PROJ-REQ-105"]
    assert r3.message == "board offline"

    assert r4.outcome is TestOutcome.PASSED
    assert r4.jama_refs == []


def test_parse_single_testsuite_root_and_merge(tmp_path: Path):
    f1 = tmp_path / "a.xml"
    f2 = tmp_path / "b.xml"
    f1.write_text(
        '<testsuite><testcase classname="a" name="t1" time="0.1">'
        '<properties><property name="jama" value="REQ-1"/></properties>'
        "</testcase></testsuite>",
        encoding="utf-8",
    )
    f2.write_text(
        '<testsuite><testcase classname="b" name="t2" time="0.2">'
        '<properties><property name="jama" value="REQ-2"/></properties>'
        "</testcase></testsuite>",
        encoding="utf-8",
    )

    merged = parse_junit_xml([f1, f2])
    assert [r.name for r in merged] == ["t1", "t2"]
    assert [r.jama_refs for r in merged] == [["REQ-1"], ["REQ-2"]]


def test_parse_errors(tmp_path: Path):
    with pytest.raises(JUnitParseError, match="not found"):
        parse_junit_xml_file(tmp_path / "missing.xml")

    bad_root = tmp_path / "bad.xml"
    bad_root.write_text("<notjunit/>", encoding="utf-8")
    with pytest.raises(JUnitParseError, match="Unexpected JUnit XML root tag"):
        parse_junit_xml_file(bad_root)
