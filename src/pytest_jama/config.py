"""Configuration loading and validation for pytest-jama."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Any

VALID_SKIP_STATUSES = frozenset({"NOT_RUN", "BLOCKED", "IGNORE"})


class JamaConfigError(ValueError):
    """Raised when required Jama configuration is missing or invalid."""


def _parse_optional_int(value: Any, name: str) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise JamaConfigError(f"Invalid integer for {name}: {value!r}") from exc


def _parse_bool(value: Any, default: bool = True) -> bool:
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        return value
    lowered = str(value).strip().lower()
    if lowered in {"1", "true", "yes", "on"}:
        return True
    if lowered in {"0", "false", "no", "off"}:
        return False
    return default


def _parse_int_list(value: Any, name: str) -> list[int]:
    if not value:
        return []
    if isinstance(value, (list, tuple)):
        items = value
    else:
        items = [part.strip() for part in str(value).split(",") if part.strip()]
    result: list[int] = []
    for item in items:
        parsed = _parse_optional_int(item, name)
        if parsed is not None:
            result.append(parsed)
    return result


def _parse_custom_fields(value: Any) -> dict[str, Any]:
    """Parse custom fields from a dict, JSON string, or list of 'key=value' strings."""
    if not value:
        return {}
    if isinstance(value, dict):
        return dict(value)
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            return {}
        if stripped.startswith("{"):
            try:
                parsed = json.loads(stripped)
            except json.JSONDecodeError as exc:
                raise JamaConfigError(f"Invalid JSON for custom_fields: {exc}") from exc
            if not isinstance(parsed, dict):
                raise JamaConfigError("JSON custom_fields must be an object.")
            return parsed
        entries = [part.strip() for part in stripped.split(",") if part.strip()]
    elif isinstance(value, (list, tuple)):
        entries = [str(item).strip() for item in value if str(item).strip()]
    else:
        raise JamaConfigError(f"Unsupported custom_fields value: {value!r}")

    result: dict[str, Any] = {}
    for entry in entries:
        if "=" not in entry:
            raise JamaConfigError(
                f"Invalid custom field {entry!r}. Expected 'key=value' format."
            )
        key, raw_val = entry.split("=", 1)
        key = key.strip()
        if not key:
            raise JamaConfigError(f"Empty custom field key in {entry!r}.")
        result[key] = raw_val.strip()
    return result


@dataclass
class JamaConfig:
    """Runtime configuration for connecting to Jama Connect and uploading results."""

    url: str | None = None
    client_id: str | None = None
    client_secret: str | None = None
    username: str | None = None
    password: str | None = None
    project_id: int | None = None
    test_plan_id: int | None = None
    test_cycle_id: int | None = None
    cycle_name: str | None = None
    test_group_ids: list[int] = field(default_factory=list)
    skip_status: str = "NOT_RUN"
    verify_ssl: bool = True
    dry_run: bool = False
    timeout: float = 30.0
    custom_fields: dict[str, Any] = field(default_factory=dict)
    include_build_metadata: bool = True
    attach_junit_paths: list[str] = field(default_factory=list)

    @property
    def uses_oauth(self) -> bool:
        return bool(self.client_id and self.client_secret)

    @property
    def uses_basic_auth(self) -> bool:
        return bool(self.username and self.password)

    def validate_auth(self) -> None:
        """Validate URL and authentication credentials."""
        if not self.url:
            raise JamaConfigError(
                "Jama URL is required. Set --jama-url / --url, JAMA_URL, or jama_url."
            )
        if not self.uses_oauth and not self.uses_basic_auth:
            raise JamaConfigError(
                "Jama credentials are required. Provide OAuth2 (JAMA_CLIENT_ID & "
                "JAMA_CLIENT_SECRET) or Basic Auth (JAMA_USERNAME & JAMA_PASSWORD)."
            )

    def validate_for_upload(self) -> None:
        """Validate all settings required for uploading test results."""
        self.validate_auth()
        if self.test_cycle_id is None and self.test_plan_id is None:
            raise JamaConfigError(
                "A target Test Cycle (--cycle / JAMA_TEST_CYCLE_ID) or Test Plan "
                "(--plan / JAMA_TEST_PLAN_ID) is required for uploading results."
            )
        normalized_skip = self.skip_status.upper()
        if normalized_skip not in VALID_SKIP_STATUSES:
            allowed = ", ".join(sorted(VALID_SKIP_STATUSES))
            raise JamaConfigError(
                f"Invalid skip status {self.skip_status!r}. Expected one of: {allowed}"
            )
        self.skip_status = normalized_skip

    @classmethod
    def from_sources(
        cls,
        *,
        cli: dict[str, Any] | None = None,
        ini: dict[str, Any] | None = None,
        env: dict[str, str] | None = None,
    ) -> JamaConfig:
        """Build JamaConfig using precedence: CLI > environment > pytest ini."""
        cli = cli or {}
        ini = ini or {}
        env_map = dict(os.environ) if env is None else env

        def pick(cli_key: str, env_key: str, ini_key: str | None = None, default: Any = None):
            val = cli.get(cli_key)
            if val is not None and val != "":
                return val
            env_val = env_map.get(env_key)
            if env_val is not None and env_val != "":
                return env_val
            if ini_key is not None:
                ini_val = ini.get(ini_key)
                if ini_val is not None and ini_val != "":
                    return ini_val
            return default

        url = pick("url", "JAMA_URL", "jama_url")
        if isinstance(url, str):
            url = url.strip().rstrip("/")

        no_verify_cli = cli.get("no_verify_ssl")
        if no_verify_cli:
            verify_ssl = False
        else:
            raw_verify = pick("verify_ssl", "JAMA_VERIFY_SSL", "jama_verify_ssl", default=True)
            verify_ssl = _parse_bool(raw_verify, default=True)

        skip_status = str(
            pick("skip_status", "JAMA_SKIP_STATUS", "jama_skip_status", default="NOT_RUN")
        ).upper()

        timeout_raw = pick("timeout", "JAMA_TIMEOUT", "jama_timeout", default=30.0)
        try:
            timeout = float(timeout_raw)
        except (TypeError, ValueError) as exc:
            raise JamaConfigError(f"Invalid timeout value: {timeout_raw!r}") from exc

        no_metadata_cli = cli.get("no_build_metadata")
        if no_metadata_cli:
            include_build_metadata = False
        else:
            raw_meta = pick(
                "include_build_metadata",
                "JAMA_INCLUDE_BUILD_METADATA",
                "jama_include_build_metadata",
                default=True,
            )
            include_build_metadata = _parse_bool(raw_meta, default=True)

        # Merge custom fields with precedence: ini < env < cli
        merged_fields: dict[str, Any] = {}
        merged_fields.update(_parse_custom_fields(ini.get("jama_custom_fields")))
        merged_fields.update(_parse_custom_fields(env_map.get("JAMA_CUSTOM_FIELDS")))
        merged_fields.update(_parse_custom_fields(cli.get("custom_fields")))

        attach_junit_raw = cli.get("attach_junit_paths") or []
        attach_junit_paths = [str(p) for p in attach_junit_raw]

        return cls(
            url=url,
            client_id=pick("client_id", "JAMA_CLIENT_ID"),
            client_secret=pick("client_secret", "JAMA_CLIENT_SECRET"),
            username=pick("username", "JAMA_USERNAME"),
            password=pick("password", "JAMA_PASSWORD"),
            project_id=_parse_optional_int(
                pick("project_id", "JAMA_PROJECT_ID", "jama_project"),
                "project_id",
            ),
            test_plan_id=_parse_optional_int(
                pick("test_plan_id", "JAMA_TEST_PLAN_ID", "jama_plan"),
                "test_plan_id",
            ),
            test_cycle_id=_parse_optional_int(
                pick("test_cycle_id", "JAMA_TEST_CYCLE_ID", "jama_cycle"),
                "test_cycle_id",
            ),
            cycle_name=pick("cycle_name", "JAMA_CYCLE_NAME", "jama_cycle_name"),
            test_group_ids=_parse_int_list(
                pick("test_group_ids", "JAMA_TEST_GROUP_IDS", "jama_test_groups"),
                "test_group_ids",
            ),
            skip_status=skip_status,
            verify_ssl=verify_ssl,
            dry_run=bool(cli.get("dry_run", False)),
            timeout=timeout,
            custom_fields=merged_fields,
            include_build_metadata=include_build_metadata,
            attach_junit_paths=attach_junit_paths,
        )
