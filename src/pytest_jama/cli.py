"""Standalone CLI for inspecting JUnit XML reports and uploading results to Jama Connect."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from pytest_jama.client import JamaAPIError, JamaClient
from pytest_jama.config import JamaConfig, JamaConfigError
from pytest_jama.coverage import compute_coverage
from pytest_jama.junit import JUnitParseError, parse_junit_xml
from pytest_jama.uploader import JamaUploader


def _add_connection_args(parser: argparse.ArgumentParser) -> None:
    conn = parser.add_argument_group("Jama Connect connection")
    conn.add_argument(
        "--url",
        default=None,
        help="Jama Connect base URL (e.g. https://company.jamacloud.com). Env: JAMA_URL.",
    )
    conn.add_argument(
        "--client-id",
        default=None,
        help="Jama OAuth2 Client ID. Env: JAMA_CLIENT_ID.",
    )
    conn.add_argument(
        "--client-secret",
        default=None,
        help="Jama OAuth2 Client Secret. Env: JAMA_CLIENT_SECRET.",
    )
    conn.add_argument(
        "--username",
        default=None,
        help="Jama Basic Auth username. Env: JAMA_USERNAME.",
    )
    conn.add_argument(
        "--password",
        default=None,
        help="Jama Basic Auth password. Env: JAMA_PASSWORD.",
    )
    conn.add_argument(
        "--no-verify-ssl",
        action="store_true",
        default=False,
        help="Disable SSL certificate verification.",
    )
    conn.add_argument(
        "--timeout",
        type=float,
        default=None,
        help="HTTP request timeout in seconds (default: 30).",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pytest-jama",
        description="Upload pytest JUnit XML results to Jama Connect or inspect Jama markers.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    # ------------------------------------------------------------------
    # upload
    # ------------------------------------------------------------------
    upload_p = subparsers.add_parser(
        "upload",
        help="Upload results from one or more JUnit XML files to Jama Connect.",
    )
    upload_p.add_argument(
        "junit_files",
        nargs="+",
        type=Path,
        help="Path(s) to pytest JUnit XML report files.",
    )
    _add_connection_args(upload_p)

    target = upload_p.add_argument_group("Jama Connect target")
    target.add_argument(
        "--project",
        dest="project_id",
        default=None,
        help="Optional Jama Project ID to scope documentKey lookups. Env: JAMA_PROJECT_ID.",
    )
    target.add_argument(
        "--cycle",
        dest="test_cycle_id",
        default=None,
        help="Existing Jama Test Cycle ID to update. Env: JAMA_TEST_CYCLE_ID.",
    )
    target.add_argument(
        "--plan",
        dest="test_plan_id",
        default=None,
        help="Jama Test Plan ID under which to create a new Test Cycle. Env: JAMA_TEST_PLAN_ID.",
    )
    target.add_argument(
        "--cycle-name",
        default=None,
        help="Name for the newly created Test Cycle (used with --plan). Env: JAMA_CYCLE_NAME.",
    )
    target.add_argument(
        "--test-group",
        action="append",
        dest="test_group_ids",
        default=None,
        help="Test Group ID(s) to include when creating a Test Cycle (repeatable).",
    )
    target.add_argument(
        "--skip-status",
        default=None,
        choices=["NOT_RUN", "BLOCKED", "IGNORE"],
        help="How to map skipped tests in Jama (default: NOT_RUN). Env: JAMA_SKIP_STATUS.",
    )
    target.add_argument(
        "--property-name",
        default="jama",
        help="JUnit XML <property> name containing Jama references (default: jama).",
    )
    target.add_argument(
        "--dry-run",
        action="store_true",
        default=False,
        help="Preview which requirements and Test Runs will change without modifying Jama.",
    )
    target.add_argument(
        "--json",
        dest="as_json",
        action="store_true",
        default=False,
        help="Output upload / dry-run summary as JSON.",
    )
    target.add_argument(
        "--strict",
        action="store_true",
        default=False,
        help="Exit non-zero if any Jama references are unresolved or unmapped.",
    )
    target.add_argument(
        "--field",
        action="append",
        dest="custom_fields",
        default=None,
        help="Custom Jama Test Run field as key=value (repeatable). Env: JAMA_CUSTOM_FIELDS.",
    )
    target.add_argument(
        "--no-build-metadata",
        action="store_true",
        default=False,
        help="Disable automatic git/CI build metadata in Test Run actualResults and cycles.",
    )
    target.add_argument(
        "--attach-junit",
        action="store_true",
        default=False,
        help="Attach the JUnit XML report file(s) to updated Jama Test Runs (requires --project).",
    )

    # ------------------------------------------------------------------
    # coverage
    # ------------------------------------------------------------------
    cov_p = subparsers.add_parser(
        "coverage",
        help="Compute requirement traceability coverage against a Jama Connect project.",
    )
    cov_p.add_argument(
        "junit_files",
        nargs="+",
        type=Path,
        help="Path(s) to pytest JUnit XML report files.",
    )
    _add_connection_args(cov_p)
    cov_opts = cov_p.add_argument_group("Coverage options")
    cov_opts.add_argument(
        "--project",
        dest="project_id",
        default=None,
        help="Jama Project ID containing requirements. Env: JAMA_PROJECT_ID.",
    )
    cov_opts.add_argument(
        "--item-type",
        action="append",
        dest="item_type_keys",
        default=None,
        help="Jama itemType key(s) to include as requirements (e.g. REQ, repeatable).",
    )
    cov_opts.add_argument(
        "--min-coverage",
        type=float,
        default=None,
        help="Fail with exit code 2 if requirement coverage percentage is below this threshold.",
    )
    cov_opts.add_argument(
        "--property-name",
        default="jama",
        help="JUnit XML <property> name containing Jama references (default: jama).",
    )
    cov_opts.add_argument(
        "--markdown",
        action="store_true",
        default=False,
        help="Output coverage report as Markdown.",
    )
    cov_opts.add_argument(
        "--json",
        dest="as_json",
        action="store_true",
        default=False,
        help="Output coverage report as JSON.",
    )

    # ------------------------------------------------------------------
    # inspect
    # ------------------------------------------------------------------
    inspect_p = subparsers.add_parser(
        "inspect",
        help="Offline inspection of Jama markers and test outcomes in JUnit XML files.",
    )
    inspect_p.add_argument(
        "junit_files",
        nargs="+",
        type=Path,
        help="Path(s) to pytest JUnit XML report files.",
    )
    inspect_p.add_argument(
        "--property-name",
        default="jama",
        help="JUnit XML <property> name containing Jama references (default: jama).",
    )
    inspect_p.add_argument(
        "--json",
        dest="as_json",
        action="store_true",
        default=False,
        help="Output parsed results as JSON.",
    )

    # ------------------------------------------------------------------
    # check-auth
    # ------------------------------------------------------------------
    auth_p = subparsers.add_parser(
        "check-auth",
        help="Verify Jama Connect credentials and API connectivity.",
    )
    _add_connection_args(auth_p)

    return parser


def _cmd_inspect(args: argparse.Namespace) -> int:
    results = parse_junit_xml(args.junit_files, property_name=args.property_name)
    marked = [r for r in results if r.jama_refs]
    unmarked_count = len(results) - len(marked)

    if args.as_json:
        payload = {
            "total_tests": len(results),
            "marked_tests": len(marked),
            "unmarked_tests": unmarked_count,
            "results": [
                {
                    "nodeid": r.nodeid,
                    "outcome": r.outcome.value,
                    "duration_seconds": r.duration_seconds,
                    "jama_refs": r.jama_refs,
                    "message": r.message,
                }
                for r in marked
            ],
        }
        print(json.dumps(payload, indent=2))
        return 0

    print(
        f"Parsed {len(results)} test(s): {len(marked)} with Jama markers, "
        f"{unmarked_count} unmarked."
    )
    if not marked:
        return 0

    headers = ("Jama Ref(s)", "Outcome", "Duration", "Test")
    rows = [
        (", ".join(r.jama_refs), r.outcome.value.upper(), f"{r.duration_seconds:.3f}s", r.nodeid)
        for r in marked
    ]
    widths = [max(len(headers[i]), *(len(row[i]) for row in rows)) for i in range(len(headers))]

    def _fmt(cols: tuple[str, ...]) -> str:
        return "  " + " | ".join(cols[i].ljust(widths[i]) for i in range(len(cols)))

    print("")
    print(_fmt(headers))
    print("  " + "-+-".join("-" * w for w in widths))
    for row in rows:
        print(_fmt(row))
    return 0


def _cmd_check_auth(args: argparse.Namespace) -> int:
    config = JamaConfig.from_sources(
        cli={
            "url": args.url,
            "client_id": args.client_id,
            "client_secret": args.client_secret,
            "username": args.username,
            "password": args.password,
            "no_verify_ssl": args.no_verify_ssl,
            "timeout": args.timeout,
        }
    )
    with JamaClient(config) as client:
        user = client.ping()
    username = user.get("username") or user.get("email") or user.get("id", "unknown")
    full_name = " ".join(
        part for part in (user.get("firstName"), user.get("lastName")) if part
    )
    label = f"{full_name} ({username})" if full_name else str(username)
    print(f"Authenticated successfully to {config.url} as {label}.")
    return 0


def _cmd_upload(args: argparse.Namespace) -> int:
    results = parse_junit_xml(args.junit_files, property_name=args.property_name)
    config = JamaConfig.from_sources(
        cli={
            "url": args.url,
            "client_id": args.client_id,
            "client_secret": args.client_secret,
            "username": args.username,
            "password": args.password,
            "project_id": args.project_id,
            "test_plan_id": args.test_plan_id,
            "test_cycle_id": args.test_cycle_id,
            "cycle_name": args.cycle_name,
            "test_group_ids": args.test_group_ids,
            "skip_status": args.skip_status,
            "no_verify_ssl": args.no_verify_ssl,
            "timeout": args.timeout,
            "dry_run": args.dry_run,
            "custom_fields": args.custom_fields,
            "no_build_metadata": args.no_build_metadata,
            "attach_junit_paths": [str(p) for p in args.junit_files] if args.attach_junit else [],
        }
    )
    config.validate_for_upload()

    with JamaClient(config) as client:
        uploader = JamaUploader(client, config)
        summary = uploader.upload(results)

    if args.as_json:
        print(json.dumps(summary.to_dict(), indent=2))
    else:
        print(summary.format_report())

    if args.strict and (
        summary.unresolved_refs
        or summary.requirements_without_test_cases
        or summary.unmapped_test_cases
        or summary.errors
    ):
        return 2
    return 0


def _cmd_coverage(args: argparse.Namespace) -> int:
    results = parse_junit_xml(args.junit_files, property_name=args.property_name)
    config = JamaConfig.from_sources(
        cli={
            "url": args.url,
            "client_id": args.client_id,
            "client_secret": args.client_secret,
            "username": args.username,
            "password": args.password,
            "project_id": args.project_id,
            "no_verify_ssl": args.no_verify_ssl,
            "timeout": args.timeout,
        }
    )
    config.validate_auth()
    if config.project_id is None:
        raise JamaConfigError(
            "A Jama Project ID (--project / JAMA_PROJECT_ID) is required for coverage reports."
        )

    with JamaClient(config) as client:
        report = compute_coverage(
            client,
            config.project_id,
            results,
            item_type_keys=args.item_type_keys,
        )

    if args.as_json:
        print(json.dumps(report.to_dict(), indent=2))
    elif args.markdown:
        print(report.format_markdown())
    else:
        print(report.format_table())

    if args.min_coverage is not None and report.coverage_percent < args.min_coverage:
        return 2
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        if args.command == "inspect":
            return _cmd_inspect(args)
        if args.command == "check-auth":
            return _cmd_check_auth(args)
        if args.command == "upload":
            return _cmd_upload(args)
        if args.command == "coverage":
            return _cmd_coverage(args)
    except (JUnitParseError, JamaConfigError, JamaAPIError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
