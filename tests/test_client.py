"""Unit tests for JamaClient using httpx.MockTransport."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from pytest_jama.client import JamaAPIError, JamaAuthError, JamaClient
from pytest_jama.config import JamaConfig
from pytest_jama.models import JamaTestRunStatus


def _oauth_config(**overrides: Any) -> JamaConfig:
    defaults: dict[str, Any] = dict(
        url="https://example.jamacloud.com",
        client_id="cid",
        client_secret="csecret",
        test_cycle_id=100,
    )
    defaults.update(overrides)
    return JamaConfig(**defaults)


def test_oauth_token_acquisition_and_401_refresh():
    token_calls = 0
    ping_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal token_calls, ping_calls
        if request.url.path == "/rest/oauth/token":
            token_calls += 1
            assert request.headers["Authorization"].startswith("Basic ")
            return httpx.Response(
                200,
                json={"access_token": f"tok-{token_calls}", "expires_in": 3600},
            )
        if request.url.path == "/rest/v1/users/current":
            ping_calls += 1
            if ping_calls == 1:
                assert request.headers["Authorization"] == "Bearer tok-1"
                return httpx.Response(401, json={"meta": {"status": "Unauthorized"}})
            assert request.headers["Authorization"] == "Bearer tok-2"
            return httpx.Response(200, json={"data": {"id": 7, "username": "alice"}})
        return httpx.Response(404)

    http = httpx.Client(
        base_url="https://example.jamacloud.com",
        transport=httpx.MockTransport(handler),
    )
    with JamaClient(_oauth_config(), http_client=http) as client:
        user = client.ping()

    assert user["username"] == "alice"
    assert token_calls == 2
    assert ping_calls == 2


def test_basic_auth_and_pagination():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"].startswith("Basic ")
        if request.url.path == "/rest/v1/testcycles/55/testruns":
            start_at = int(request.url.params.get("startAt", "0"))
            if start_at == 0:
                return httpx.Response(
                    200,
                    json={
                        "meta": {
                            "pageInfo": {"startIndex": 0, "resultCount": 1, "totalResults": 2}
                        },
                        "data": [
                            {
                                "id": 1001,
                                "documentKey": "PROJ-TR-1",
                                "fields": {
                                    "testCase": 501,
                                    "testRunStatus": "NOT_RUN",
                                    "name": "R1",
                                },
                            }
                        ],
                    },
                )
            return httpx.Response(
                200,
                json={
                    "meta": {"pageInfo": {"startIndex": 1, "resultCount": 1, "totalResults": 2}},
                    "data": [
                        {
                            "id": 1002,
                            "documentKey": "PROJ-TR-2",
                            "fields": {"testCase": 502, "testRunStatus": "PASSED", "name": "R2"},
                        }
                    ],
                },
            )
        return httpx.Response(404)

    config = JamaConfig(
        url="https://example.jamacloud.com",
        username="bob",
        password="pw",
        test_cycle_id=55,
    )
    http = httpx.Client(
        base_url="https://example.jamacloud.com",
        transport=httpx.MockTransport(handler),
    )
    with JamaClient(config, http_client=http) as client:
        runs = client.get_test_runs(55)

    assert len(runs) == 2
    assert [r.id for r in runs] == [1001, 1002]
    assert runs[0].test_case_id == 501
    assert runs[1].status == "PASSED"


def test_item_lookup_downstream_cycle_create_and_run_update():
    captured_requests: list[tuple[str, str, dict | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        is_json = bool(request.content and request.url.path != "/rest/oauth/token")
        body = json.loads(request.content.decode()) if is_json else None
        captured_requests.append((request.method, request.url.path, body))

        if request.url.path == "/rest/oauth/token":
            return httpx.Response(200, json={"access_token": "tok", "expires_in": 3600})
        if request.url.path == "/rest/v1/itemtypes":
            return httpx.Response(
                200,
                json={
                    "meta": {"pageInfo": {"resultCount": 2, "totalResults": 2}},
                    "data": [
                        {"id": 24, "typeKey": "REQ", "category": "CORE"},
                        {"id": 26, "typeKey": "TC", "category": "TEST_CASE"},
                    ],
                },
            )
        if request.url.path == "/rest/v1/abstractitems":
            assert request.url.params.get("documentKey") == "PROJ-REQ-10"
            return httpx.Response(
                200,
                json={
                    "meta": {"pageInfo": {"resultCount": 1, "totalResults": 1}},
                    "data": [
                        {
                            "id": 100,
                            "documentKey": "PROJ-REQ-10",
                            "itemType": 24,
                            "fields": {"name": "Boot Req"},
                        }
                    ],
                },
            )
        if request.url.path == "/rest/v1/items/100/downstreamrelated":
            return httpx.Response(
                200,
                json={
                    "meta": {"pageInfo": {"resultCount": 1, "totalResults": 1}},
                    "data": [
                        {
                            "id": 200,
                            "documentKey": "PROJ-TC-20",
                            "itemType": 26,
                            "fields": {"name": "Boot TC"},
                        }
                    ],
                },
            )
        if request.url.path == "/rest/v1/testplans/77/testcycles" and request.method == "POST":
            return httpx.Response(201, json={"meta": {"id": 888}})
        if request.url.path == "/rest/v1/testruns/9001" and request.method == "PUT":
            return httpx.Response(200, json={"meta": {"status": "OK"}})
        return httpx.Response(404)

    http = httpx.Client(
        base_url="https://example.jamacloud.com",
        transport=httpx.MockTransport(handler),
    )
    with JamaClient(_oauth_config(), http_client=http) as client:
        req = client.get_item_by_document_key("PROJ-REQ-10")
        assert req is not None
        assert not client.is_test_case_type(req.item_type_id)

        downstream = client.get_downstream_related(req.id)
        assert len(downstream) == 1
        assert client.is_test_case_type(downstream[0].item_type_id)

        cycle_id = client.create_test_cycle(77, "Nightly", test_group_ids=[12])
        assert cycle_id == 888

        client.update_test_run(
            9001,
            JamaTestRunStatus.PASSED,
            actual_results="all green",
            duration_ms=250,
        )

    put_req = next(r for r in captured_requests if r[0] == "PUT")
    assert put_req[2] == {
        "fields": {
            "testRunStatus": "PASSED",
            "actualResults": "all green",
            "duration": 250,
        }
    }


def test_auth_error_raises():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, text="Bad credentials")

    http = httpx.Client(
        base_url="https://example.jamacloud.com",
        transport=httpx.MockTransport(handler),
    )
    with JamaClient(_oauth_config(), http_client=http) as client, pytest.raises(JamaAuthError):
        client.ping()


def test_api_error_raises():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/rest/oauth/token":
            return httpx.Response(200, json={"access_token": "tok", "expires_in": 3600})
        return httpx.Response(500, text="Internal error")

    http = httpx.Client(
        base_url="https://example.jamacloud.com",
        transport=httpx.MockTransport(handler),
    )
    with JamaClient(_oauth_config(), http_client=http) as client, pytest.raises(JamaAPIError):
        client.ping()


def test_attachment_upload_and_steps_custom_fields(tmp_path):
    log_file = tmp_path / "trace.log"
    log_file.write_text("boot ok\n", encoding="utf-8")
    seen_puts: list[tuple[str, bytes]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/rest/oauth/token":
            return httpx.Response(200, json={"access_token": "tok", "expires_in": 3600})
        if request.url.path == "/rest/v1/projects/42/attachments" and request.method == "POST":
            return httpx.Response(201, json={"meta": {"id": 7001}})
        if request.url.path == "/rest/v1/attachments/7001/file" and request.method == "PUT":
            seen_puts.append((request.url.path, request.content))
            return httpx.Response(200, json={"meta": {"status": "OK"}})
        if request.url.path == "/rest/v1/testruns/9001/attachments" and request.method == "POST":
            body = json.loads(request.content.decode())
            assert body == {"attachment": 7001}
            return httpx.Response(200, json={"meta": {"status": "OK"}})
        if request.url.path == "/rest/v1/testruns/9001" and request.method == "PUT":
            body = json.loads(request.content.decode())
            assert body["fields"]["testRunSteps"] == [{"status": "PASSED", "notes": "ok"}]
            assert body["fields"]["build_sha$42"] == "abc123"
            return httpx.Response(200, json={"meta": {"status": "OK"}})
        return httpx.Response(404)

    http = httpx.Client(
        base_url="https://example.jamacloud.com",
        transport=httpx.MockTransport(handler),
    )
    with JamaClient(_oauth_config(), http_client=http) as client:
        att_id = client.upload_attachment(42, log_file)
        assert att_id == 7001
        client.attach_to_test_run(9001, att_id)
        client.update_test_run(
            9001,
            JamaTestRunStatus.PASSED,
            test_run_steps=[{"status": "PASSED", "notes": "ok"}],
            custom_fields={"build_sha$42": "abc123"},
        )

    assert len(seen_puts) == 1
    assert b"boot ok" in seen_puts[0][1]
