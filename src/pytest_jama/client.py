"""Lightweight synchronous Jama Connect REST v1 client built on httpx."""

from __future__ import annotations

import mimetypes
import time
from datetime import date
from pathlib import Path
from typing import Any

import httpx

from pytest_jama.config import JamaConfig
from pytest_jama.models import JamaItem, JamaTestRun, JamaTestRunStatus


class JamaAPIError(RuntimeError):
    """Raised when the Jama Connect REST API returns an error response."""

    def __init__(self, message: str, status_code: int | None = None, body: str | None = None):
        super().__init__(message)
        self.status_code = status_code
        self.body = body


class JamaAuthError(JamaAPIError):
    """Raised when authentication with Jama Connect fails."""


class JamaClient:
    """Client for Jama Connect REST v1 API supporting OAuth2 and Basic Auth."""

    REST_PREFIX = "/rest/v1"
    OAUTH_TOKEN_PATH = "/rest/oauth/token"  # noqa: S105  # nosec B105
    MAX_RESULTS_PER_PAGE = 50
    MAX_RETRIES = 3

    def __init__(
        self,
        config: JamaConfig,
        *,
        http_client: httpx.Client | None = None,
    ) -> None:
        config.validate_auth()
        self.config = config
        self._base_url = (config.url or "").rstrip("/")
        self._owns_client = http_client is None
        self._http = http_client or httpx.Client(
            base_url=self._base_url,
            verify=config.verify_ssl,
            timeout=config.timeout,
        )
        self._access_token: str | None = None
        self._token_expires_at: float = 0.0
        self._item_types_cache: dict[int, dict[str, Any]] | None = None

    def close(self) -> None:
        if self._owns_client:
            self._http.close()

    def __enter__(self) -> JamaClient:
        return self

    def __exit__(self, *args: Any) -> None:
        self.close()

    # ------------------------------------------------------------------
    # Authentication & low-level request helpers
    # ------------------------------------------------------------------

    def _fetch_oauth_token(self) -> str:
        """Obtain a new OAuth2 Bearer token via client credentials grant."""
        if not self.config.client_id or not self.config.client_secret:
            raise JamaAuthError("OAuth2 client_id and client_secret are required.")
        response = self._http.post(
            self.OAUTH_TOKEN_PATH,
            data={"grant_type": "client_credentials"},
            auth=(self.config.client_id, self.config.client_secret),
            headers={"Accept": "application/json"},
        )
        if response.status_code >= 400:
            raise JamaAuthError(
                f"OAuth2 token request failed ({response.status_code}): {response.text}",
                status_code=response.status_code,
                body=response.text,
            )
        payload = response.json()
        token = payload.get("access_token")
        if not token:
            raise JamaAuthError("OAuth2 token response did not contain 'access_token'.")
        expires_in = float(payload.get("expires_in", 3600))
        # Refresh 60 seconds early to avoid race conditions
        self._access_token = str(token)
        self._token_expires_at = time.monotonic() + max(0.0, expires_in - 60.0)
        return self._access_token

    def _get_auth_headers_and_auth(
        self,
    ) -> tuple[dict[str, str], tuple[str, str] | None]:
        if self.config.uses_oauth:
            if not self._access_token or time.monotonic() >= self._token_expires_at:
                self._fetch_oauth_token()
            return {"Authorization": f"Bearer {self._access_token}"}, None
        if not self.config.username or not self.config.password:
            raise JamaAuthError("Basic Auth username and password are required.")
        return {}, (self.config.username, self.config.password)

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Execute an authenticated REST v1 request with token refresh and retry."""
        full_path = f"{self.REST_PREFIX}{path}" if not path.startswith("/rest/") else path
        refreshed_once = False

        for attempt in range(self.MAX_RETRIES + 1):
            headers, auth = self._get_auth_headers_and_auth()
            headers["Accept"] = "application/json"
            if json_body is not None:
                headers["Content-Type"] = "application/json"

            response = self._http.request(
                method,
                full_path,
                params=params,
                json=json_body,
                headers=headers,
                auth=auth,
            )

            # Retry once on 401 with a fresh OAuth2 token
            if response.status_code == 401 and self.config.uses_oauth and not refreshed_once:
                refreshed_once = True
                self._access_token = None
                continue

            # Backoff on rate-limiting or transient server errors
            if response.status_code in {429, 502, 503, 504} and attempt < self.MAX_RETRIES:
                retry_after = response.headers.get("Retry-After")
                delay = float(retry_after) if retry_after and retry_after.isdigit() else 0.5 * (
                    2**attempt
                )
                time.sleep(min(delay, 10.0))
                continue

            if response.status_code == 401:
                raise JamaAuthError(
                    f"Authentication failed ({response.status_code}): {response.text}",
                    status_code=response.status_code,
                    body=response.text,
                )

            if response.status_code >= 400:
                raise JamaAPIError(
                    f"Jama API {method} {full_path} failed ({response.status_code}): "
                    f"{response.text}",
                    status_code=response.status_code,
                    body=response.text,
                )

            if not response.content:
                return {}
            return response.json()

        raise JamaAPIError(f"Jama API {method} {full_path} exhausted retries.")

    def _get_paginated(
        self,
        path: str,
        *,
        params: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        """Retrieve all pages from a Jama REST v1 list endpoint."""
        results: list[dict[str, Any]] = []
        start_at = 0
        base_params = dict(params or {})

        while True:
            page_params = {
                **base_params,
                "startAt": start_at,
                "maxResults": self.MAX_RESULTS_PER_PAGE,
            }
            payload = self._request("GET", path, params=page_params)
            data = payload.get("data", [])
            if isinstance(data, list):
                results.extend(data)
            else:
                break

            page_info = payload.get("meta", {}).get("pageInfo", {})
            result_count = int(page_info.get("resultCount", len(data)))
            total_results = int(page_info.get("totalResults", len(results)))

            if result_count == 0 or start_at + result_count >= total_results:
                break
            start_at += result_count

        return results

    # ------------------------------------------------------------------
    # High-level Jama REST v1 operations
    # ------------------------------------------------------------------

    def ping(self) -> dict[str, Any]:
        """Verify credentials and return the authenticated user object."""
        payload = self._request("GET", "/users/current")
        return payload.get("data", payload)

    def get_item_types(self) -> dict[int, dict[str, Any]]:
        """Fetch and cache all Jama item types keyed by itemType ID."""
        if self._item_types_cache is None:
            raw_types = self._get_paginated("/itemtypes")
            self._item_types_cache = {
                int(item_type["id"]): item_type for item_type in raw_types if "id" in item_type
            }
        return self._item_types_cache

    def is_test_case_type(self, item_type_id: int) -> bool:
        """Return True if the given itemType ID represents a Jama Test Case."""
        item_types = self.get_item_types()
        info = item_types.get(item_type_id, {})
        category = str(info.get("category", "")).upper()
        type_key = str(info.get("typeKey", "")).upper()
        return category == "TEST_CASE" or type_key == "TC"

    @staticmethod
    def _parse_item(raw: dict[str, Any]) -> JamaItem:
        fields = raw.get("fields", {}) or {}
        return JamaItem(
            id=int(raw["id"]),
            document_key=str(raw.get("documentKey", "")),
            item_type_id=int(raw.get("itemType", 0)),
            name=str(fields.get("name", "")),
            fields=fields,
        )

    def get_item_by_id(self, item_id: int) -> JamaItem | None:
        """Fetch a single Jama item by its numeric ID, or None if not found."""
        try:
            payload = self._request("GET", f"/items/{item_id}")
        except JamaAPIError as exc:
            if exc.status_code == 404:
                return None
            raise
        data = payload.get("data")
        if not isinstance(data, dict):
            return None
        return self._parse_item(data)

    def get_item_by_document_key(
        self,
        document_key: str,
        *,
        project_id: int | None = None,
    ) -> JamaItem | None:
        """Look up a Jama item by its documentKey (e.g. PROJ-REQ-123)."""
        params: dict[str, Any] = {"documentKey": document_key}
        effective_project = project_id if project_id is not None else self.config.project_id
        if effective_project is not None:
            params["project"] = effective_project
        items = self._get_paginated("/abstractitems", params=params)
        for raw in items:
            if str(raw.get("documentKey", "")).upper() == document_key.upper():
                return self._parse_item(raw)
        if items:
            return self._parse_item(items[0])
        return None

    def get_downstream_related(self, item_id: int) -> list[JamaItem]:
        """Return all downstream related items for a given Jama item ID."""
        raw_items = self._get_paginated(f"/items/{item_id}/downstreamrelated")
        return [self._parse_item(raw) for raw in raw_items if "id" in raw]

    def create_test_cycle(
        self,
        test_plan_id: int,
        name: str,
        *,
        description: str = "",
        start_date: str | None = None,
        end_date: str | None = None,
        test_group_ids: list[int] | None = None,
    ) -> int:
        """Create a new Test Cycle under a Test Plan and return the new cycle ID."""
        today = date.today().isoformat()
        payload: dict[str, Any] = {
            "fields": {
                "name": name,
                "description": description,
                "startDate": start_date or today,
                "endDate": end_date or today,
            }
        }
        if test_group_ids:
            payload["testRunGenerationConfig"] = {
                "testGroupsToInclude": list(test_group_ids),
            }
        response = self._request("POST", f"/testplans/{test_plan_id}/testcycles", json_body=payload)
        meta = response.get("meta", {})
        cycle_id = meta.get("id")
        if cycle_id is None:
            data = response.get("data", {})
            if isinstance(data, dict):
                cycle_id = data.get("id")
        if cycle_id is None:
            raise JamaAPIError(
                f"Failed to determine created Test Cycle ID from response: {response}"
            )
        return int(cycle_id)

    def get_test_runs(self, test_cycle_id: int) -> list[JamaTestRun]:
        """Return all Test Runs inside a given Test Cycle."""
        raw_runs = self._get_paginated(f"/testcycles/{test_cycle_id}/testruns")
        runs: list[JamaTestRun] = []
        for raw in raw_runs:
            fields = raw.get("fields", {}) or {}
            test_case = fields.get("testCase")
            if test_case is None:
                continue
            runs.append(
                JamaTestRun(
                    id=int(raw["id"]),
                    test_case_id=int(test_case),
                    status=fields.get("testRunStatus"),
                    name=str(fields.get("name", "")),
                    document_key=str(raw.get("documentKey", "")),
                )
            )
        return runs

    def get_project_items(
        self,
        project_id: int,
        *,
        item_type_ids: list[int] | None = None,
    ) -> list[JamaItem]:
        """Return items in a Jama project, optionally filtered by itemType IDs."""
        params: dict[str, Any] = {"project": project_id}
        if item_type_ids:
            params["itemType"] = item_type_ids
        raw_items = self._get_paginated("/abstractitems", params=params)
        return [self._parse_item(raw) for raw in raw_items if "id" in raw]

    def get_test_run(self, test_run_id: int) -> dict[str, Any]:
        """Fetch the full raw Test Run payload (including testRunSteps)."""
        payload = self._request("GET", f"/testruns/{test_run_id}")
        data = payload.get("data")
        return data if isinstance(data, dict) else {}

    def update_test_run(
        self,
        test_run_id: int,
        status: JamaTestRunStatus,
        *,
        actual_results: str | None = None,
        duration_ms: int | None = None,
        test_run_steps: list[dict[str, Any]] | None = None,
        custom_fields: dict[str, Any] | None = None,
    ) -> None:
        """Update a Test Run's execution status, actualResults, duration, steps, and fields."""
        fields: dict[str, Any] = {"testRunStatus": status.value}
        if actual_results is not None:
            fields["actualResults"] = actual_results
        if duration_ms is not None:
            fields["duration"] = int(duration_ms)
        if test_run_steps is not None:
            fields["testRunSteps"] = test_run_steps
        if custom_fields:
            fields.update(custom_fields)
        self._request("PUT", f"/testruns/{test_run_id}", json_body={"fields": fields})

    def upload_attachment(
        self,
        project_id: int,
        file_path: Path | str,
        *,
        description: str = "",
    ) -> int:
        """Create a Jama attachment in a project and upload its file contents."""
        path = Path(file_path)
        if not path.is_file():
            raise JamaAPIError(f"Attachment file not found: {path}")

        create_payload = {
            "fields": {
                "name": path.name,
                "description": description or f"Uploaded by pytest-jama ({path.name})",
            }
        }
        created = self._request(
            "POST",
            f"/projects/{project_id}/attachments",
            json_body=create_payload,
        )
        attachment_id = created.get("meta", {}).get("id")
        if attachment_id is None and isinstance(created.get("data"), dict):
            attachment_id = created["data"].get("id")
        if attachment_id is None:
            raise JamaAPIError(
                f"Failed to determine created attachment ID from response: {created}"
            )

        mime_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        headers, auth = self._get_auth_headers_and_auth()
        headers["Accept"] = "application/json"
        file_bytes = path.read_bytes()
        response = self._http.put(
            f"{self.REST_PREFIX}/attachments/{int(attachment_id)}/file",
            files={"file": (path.name, file_bytes, mime_type)},
            headers=headers,
            auth=auth if auth is not None else httpx.USE_CLIENT_DEFAULT,
        )
        if response.status_code >= 400:
            raise JamaAPIError(
                f"Failed to upload attachment file '{path.name}' "
                f"({response.status_code}): {response.text}",
                status_code=response.status_code,
                body=response.text,
            )
        return int(attachment_id)

    def attach_to_test_run(self, test_run_id: int, attachment_id: int) -> None:
        """Link an existing Jama attachment to a Test Run."""
        self._request(
            "POST",
            f"/testruns/{test_run_id}/attachments",
            json_body={"attachment": int(attachment_id)},
        )
