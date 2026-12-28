import asyncio
import json
import logging
import os
import subprocess
import sys
from datetime import date
from pathlib import Path
from urllib.error import URLError

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from finance_bot.api import auth
from finance_bot.api import mcp as mcp_api
from finance_bot.api.server import create_app
from finance_bot.database import connection
from finance_bot.services import mcp_operations
from finance_mcp import server as stdio_server

ROOT = Path(__file__).resolve().parents[1]
TOKEN = "stdio-test-agent-token"
TODAY = date(2026, 9, 21)
READ_NAMES = [
    "finance_get_week",
    "finance_get_snapshot",
    "finance_list_operations",
    "finance_list_categories",
    "finance_get_operation",
    "finance_list_personal_debts",
    "finance_get_personal_debt",
    "finance_list_debts",
    "finance_get_debt",
    "finance_get_debts_summary",
    "finance_get_balance",
    "finance_get_balance_history",
    "finance_get_budget",
    "finance_get_budget_settings",
    "finance_list_subscriptions",
    "finance_get_upcoming",
    "finance_get_summary",
    "finance_get_category_comparison",
    "finance_search_operations",
    "finance_get_crypto",
]
WRITE_NAMES = [
    "finance_create_operation",
    "finance_update_operation",
    "finance_confirm_operation",
    "finance_delete_operation",
    "finance_restore_operation",
    "finance_create_personal_debt",
    "finance_update_personal_debt",
    "finance_set_personal_debt_archived",
    "finance_pay_personal_debt",
    "finance_create_debt",
    "finance_update_debt",
    "finance_adjust_debt_balance",
    "finance_set_debt_archived",
    "finance_pay_debt",
    "finance_set_balance_anchor",
    "finance_update_budget_settings",
    "finance_create_subscription",
    "finance_update_subscription",
    "finance_cancel_subscription",
    "finance_charge_subscription",
    "finance_create_crypto_transaction",
    "finance_set_crypto_holding",
    "finance_delete_crypto_transaction",
    "finance_set_crypto_overview_visibility",
]


@pytest.fixture
async def sqlite_database(tmp_path, monkeypatch):
    await connection.close_pool()
    monkeypatch.setattr(connection, "DB_PATH", str(tmp_path / "finance.db"))
    monkeypatch.setattr(connection, "DB_REQUIRE_PERSISTENT_DIR", False)
    await connection.init_pool()
    try:
        yield tmp_path / "finance.db"
    finally:
        await connection.close_pool()


def _app_client():
    return TestClient(TestServer(create_app()))


def _rpc(method, params=None, request_id=1):
    message = {"jsonrpc": "2.0", "id": request_id, "method": method}
    if params is not None:
        message["params"] = params
    return message


def _modern_message(method, params=None, request_id=1):
    value = dict(params or {})
    value["_meta"] = {
        "io.modelcontextprotocol/protocolVersion": "2026-07-28",
        "io.modelcontextprotocol/clientCapabilities": {},
    }
    return _rpc(method, value, request_id)


def _base_url(client):
    return str(client.make_url("/")).rstrip("/")


def _stdio_server(client, token=TOKEN):
    return stdio_server.MCPServer(
        stdio_server.FinanceClient(_base_url(client), token)
    )


def _subprocess_env(client):
    env = dict(os.environ)
    env["FINANCE_API_URL"] = _base_url(client)
    env["FINANCE_AGENT_TOKEN"] = TOKEN
    return env


async def _post_mcp(client, message):
    response = await client.post(
        "/mcp",
        data=json.dumps(message),
        headers={
            "Authorization": f"Bearer {TOKEN}",
            "Content-Type": "application/json",
        },
    )
    assert response.status == 200
    return await response.json()


def _create_arguments(key="stdio-create-key-0001", **overrides):
    arguments = {
        "idempotency_key": key,
        "type": "расход",
        "amount": "100.00",
        "category": "Еда дома",
        "op_date": TODAY.isoformat(),
    }
    arguments.update(overrides)
    return arguments


async def test_stdio_proxies_same_tools_list_and_new_read_tools(
    sqlite_database, monkeypatch
):
    monkeypatch.setattr(auth, "FINANCE_AGENT_TOKEN", TOKEN)
    monkeypatch.setattr(mcp_api, "FINANCE_MCP_WRITE_ENABLED", False)
    async with _app_client() as client:
        stdio = _stdio_server(client)

        list_message = _rpc("tools/list")
        direct_list = await _post_mcp(client, list_message)
        proxied_list = await asyncio.to_thread(stdio.handle, list_message)
        assert proxied_list == direct_list
        assert [tool["name"] for tool in proxied_list["result"]["tools"]] == READ_NAMES

        modern_message = _modern_message("tools/list", request_id=2)
        direct_modern = await _post_mcp(client, modern_message)
        proxied_modern = await asyncio.to_thread(stdio.handle, modern_message)
        assert proxied_modern == direct_modern
        assert proxied_modern["result"]["resultType"] == "complete"

        call_message = _rpc(
            "tools/call",
            {"name": "finance_list_categories", "arguments": {}},
            request_id=3,
        )
        direct_call = await _post_mcp(client, call_message)
        proxied_call = await asyncio.to_thread(stdio.handle, call_message)
        assert proxied_call == direct_call
        assert proxied_call["result"]["structuredContent"]["expense"]


async def test_stdio_lists_and_executes_write_tools_when_enabled(
    sqlite_database, monkeypatch
):
    monkeypatch.setattr(auth, "FINANCE_AGENT_TOKEN", TOKEN)
    monkeypatch.setattr(mcp_api, "FINANCE_MCP_WRITE_ENABLED", True)
    monkeypatch.setattr(mcp_operations, "effective_today", lambda: TODAY)
    async with _app_client() as client:
        stdio = _stdio_server(client)

        list_message = _rpc("tools/list")
        direct_list = await _post_mcp(client, list_message)
        proxied_list = await asyncio.to_thread(stdio.handle, list_message)
        assert proxied_list == direct_list
        tools = proxied_list["result"]["tools"]
        assert [tool["name"] for tool in tools] == READ_NAMES + WRITE_NAMES
        delete_tool = next(tool for tool in tools if tool["name"] == "finance_delete_operation")
        assert delete_tool["annotations"] == {
            "readOnlyHint": False,
            "destructiveHint": True,
            "idempotentHint": True,
        }

        create_message = _rpc(
            "tools/call",
            {
                "name": "finance_create_operation",
                "arguments": _create_arguments(),
            },
            request_id=2,
        )
        created = await asyncio.to_thread(stdio.handle, create_message)
        created_payload = created["result"]["structuredContent"]
        assert created["result"].get("isError") is not True
        assert created_payload["created"] is True
        assert created_payload["replayed"] is False
        operation_id = created_payload["operation"]["id"]

        replay_message = _rpc(
            "tools/call",
            {
                "name": "finance_create_operation",
                "arguments": _create_arguments(),
            },
            request_id=3,
        )
        replayed = await asyncio.to_thread(stdio.handle, replay_message)
        replayed_payload = replayed["result"]["structuredContent"]
        assert replayed_payload["replayed"] is True
        assert replayed_payload["operation"]["id"] == operation_id

        conflict_message = _rpc(
            "tools/call",
            {
                "name": "finance_create_operation",
                "arguments": _create_arguments(amount="200.00"),
            },
            request_id=4,
        )
        conflict = await asyncio.to_thread(stdio.handle, conflict_message)
        assert conflict["result"]["isError"] is True
        assert conflict["result"]["structuredContent"] == {
            "error": "idempotency_conflict"
        }

        pool = connection.get_pool()
        operations = await pool.fetchrow("SELECT count(*) AS count FROM operations")
        assert operations["count"] == 1


async def test_stdio_proxies_personal_debt_reads_and_writes(
    sqlite_database, monkeypatch
):
    monkeypatch.setattr(auth, "FINANCE_AGENT_TOKEN", TOKEN)
    monkeypatch.setattr(mcp_api, "FINANCE_MCP_WRITE_ENABLED", True)
    monkeypatch.setattr(mcp_operations, "effective_today", lambda: TODAY)
    async with _app_client() as client:
        stdio = _stdio_server(client)
        list_message = _rpc("tools/list")
        direct_list = await _post_mcp(client, list_message)
        proxied_list = await asyncio.to_thread(stdio.handle, list_message)
        assert proxied_list == direct_list
        names = [tool["name"] for tool in proxied_list["result"]["tools"]]
        for name in (
            "finance_list_personal_debts",
            "finance_get_personal_debt",
            "finance_create_personal_debt",
            "finance_update_personal_debt",
            "finance_set_personal_debt_archived",
            "finance_pay_personal_debt",
        ):
            assert name in names

        create_message = _rpc(
            "tools/call",
            {
                "name": "finance_create_personal_debt",
                "arguments": {
                    "idempotency_key": "stdio-debt-key-001",
                    "person": "Анна",
                    "direction": "owed_to_me",
                    "principal": "100.00",
                    "opened_at": TODAY.isoformat(),
                },
            },
            request_id=2,
        )
        created = await asyncio.to_thread(stdio.handle, create_message)
        payload = created["result"]["structuredContent"]
        assert created["result"].get("isError") is not True
        assert payload["created"] is True
        assert payload["debt"]["principal"] == "100.00"

        list_debts_message = _rpc(
            "tools/call",
            {"name": "finance_list_personal_debts", "arguments": {}},
            request_id=3,
        )
        listed = await asyncio.to_thread(stdio.handle, list_debts_message)
        items = listed["result"]["structuredContent"]["items"]
        assert [item["person"] for item in items] == ["Анна"]

        get_message = _rpc(
            "tools/call",
            {
                "name": "finance_get_personal_debt",
                "arguments": {"id": payload["debt"]["id"]},
            },
            request_id=4,
        )
        fetched = await asyncio.to_thread(stdio.handle, get_message)
        payments = fetched["result"]["structuredContent"]["payments"]
        assert len(payments) == 1
        assert payments[0]["kind"] == "advance"
        assert payments[0]["direction"] == "out"
        assert payments[0]["cash_effect"] == "already_in_balance"

        pool = connection.get_pool()
        operations = await pool.fetchrow("SELECT count(*) AS count FROM operations")
        assert operations["count"] == 0


async def test_stdio_proxies_debt_reads_and_writes(sqlite_database, monkeypatch):
    monkeypatch.setattr(auth, "FINANCE_AGENT_TOKEN", TOKEN)
    monkeypatch.setattr(mcp_api, "FINANCE_MCP_WRITE_ENABLED", True)
    async with _app_client() as client:
        stdio = _stdio_server(client)
        list_message = _rpc("tools/list")
        proxied_list = await asyncio.to_thread(stdio.handle, list_message)
        names = [tool["name"] for tool in proxied_list["result"]["tools"]]
        for name in (
            "finance_list_debts",
            "finance_get_debt",
            "finance_get_debts_summary",
            "finance_get_balance",
            "finance_get_balance_history",
            "finance_get_budget",
            "finance_get_budget_settings",
            "finance_list_subscriptions",
            "finance_get_upcoming",
            "finance_get_summary",
            "finance_get_category_comparison",
            "finance_search_operations",
            "finance_get_crypto",
            "finance_create_debt",
            "finance_update_debt",
            "finance_adjust_debt_balance",
            "finance_set_debt_archived",
            "finance_pay_debt",
            "finance_create_subscription",
            "finance_update_subscription",
            "finance_cancel_subscription",
            "finance_charge_subscription",
        ):
            assert name in names

        create_message = _rpc(
            "tools/call",
            {
                "name": "finance_create_debt",
                "arguments": {
                    "idempotency_key": "stdio-credit-key-001",
                    "creditor": "Сбер",
                    "principal": "100.00",
                },
            },
            request_id=2,
        )
        created = await asyncio.to_thread(stdio.handle, create_message)
        payload = created["result"]["structuredContent"]
        assert created["result"].get("isError") is not True
        assert payload["created"] is True
        assert payload["debt"]["principal"] == "100.00"

        list_debts_message = _rpc(
            "tools/call",
            {"name": "finance_list_debts", "arguments": {}},
            request_id=3,
        )
        listed = await asyncio.to_thread(stdio.handle, list_debts_message)
        items = listed["result"]["structuredContent"]["items"]
        assert [item["creditor"] for item in items] == ["Сбер"]

        summary_message = _rpc(
            "tools/call",
            {"name": "finance_get_debts_summary", "arguments": {}},
            request_id=4,
        )
        summary = await asyncio.to_thread(stdio.handle, summary_message)
        assert summary["result"]["structuredContent"]["total_principal"] == "100.00"

        pay_message = _rpc(
            "tools/call",
            {
                "name": "finance_pay_debt",
                "arguments": {
                    "idempotency_key": "stdio-pay-key-001",
                    "id": payload["debt"]["id"],
                    "amount": "40.00",
                    "principal_amount": "40.00",
                    "date": TODAY.isoformat(),
                },
            },
            request_id=5,
        )
        paid = await asyncio.to_thread(stdio.handle, pay_message)
        paid_payload = paid["result"]["structuredContent"]
        assert paid["result"].get("isError") is not True
        assert paid_payload["paid"] is True
        assert paid_payload["debt"]["balance"] == "60.00"

        pool = connection.get_pool()
        operations = await pool.fetchrow("SELECT count(*) AS count FROM operations")
        assert operations["count"] == 1


async def test_stdio_hides_write_tools_and_returns_write_disabled(
    sqlite_database, monkeypatch
):
    monkeypatch.setattr(auth, "FINANCE_AGENT_TOKEN", TOKEN)
    monkeypatch.setattr(mcp_api, "FINANCE_MCP_WRITE_ENABLED", False)
    monkeypatch.setattr(mcp_operations, "effective_today", lambda: TODAY)
    async with _app_client() as client:
        stdio = _stdio_server(client)

        list_message = _rpc("tools/list")
        direct_list = await _post_mcp(client, list_message)
        proxied_list = await asyncio.to_thread(stdio.handle, list_message)
        assert proxied_list == direct_list
        names = [tool["name"] for tool in proxied_list["result"]["tools"]]
        assert names == READ_NAMES
        assert not set(names) & set(WRITE_NAMES)

        create_message = _rpc(
            "tools/call",
            {
                "name": "finance_create_operation",
                "arguments": _create_arguments(),
            },
            request_id=2,
        )
        rejected = await asyncio.to_thread(stdio.handle, create_message)
        assert rejected["result"]["isError"] is True
        assert rejected["result"]["structuredContent"] == {"error": "write_disabled"}
        assert json.loads(rejected["result"]["content"][0]["text"]) == {
            "error": "write_disabled"
        }

        pool = connection.get_pool()
        operations = await pool.fetchrow("SELECT count(*) AS count FROM operations")
        assert operations["count"] == 0


async def test_stdio_passes_server_tool_errors_through_unchanged(
    sqlite_database, monkeypatch
):
    monkeypatch.setattr(auth, "FINANCE_AGENT_TOKEN", TOKEN)
    async with _app_client() as client:
        stdio = _stdio_server(client)
        message = _rpc(
            "tools/call",
            {"name": "finance_get_operation", "arguments": {"id": 999999}},
            request_id=5,
        )
        direct = await _post_mcp(client, message)
        proxied = await asyncio.to_thread(stdio.handle, message)
        assert proxied == direct
        assert proxied["result"]["isError"] is True
        assert proxied["result"]["structuredContent"] == {"error": "not_found"}

        invalid_message = _rpc(
            "tools/call",
            {
                "name": "finance_get_week",
                "arguments": {"week_start": "20260921"},
            },
            request_id=6,
        )
        direct_invalid = await _post_mcp(client, invalid_message)
        proxied_invalid = await asyncio.to_thread(stdio.handle, invalid_message)
        assert proxied_invalid == direct_invalid
        assert "YYYY-MM-DD" in proxied_invalid["result"]["structuredContent"]["detail"]


def test_stdio_forwards_jsonrpc_errors_and_unknown_tool():
    class FakeClient:
        token = "fake-secret-token"

        def __init__(self, response):
            self.response = response
            self.calls = []

        def mcp_post(self, message):
            self.calls.append(message)
            return self.response

    message = _rpc(
        "tools/call",
        {"name": "finance_get_week", "arguments": {}},
        request_id=7,
    )
    server_error = {
        "jsonrpc": "2.0",
        "id": 7,
        "error": {"code": -32099, "message": "server failure", "data": {"x": 1}},
    }
    fake = FakeClient(server_error)
    mcp = stdio_server.MCPServer(fake)
    assert mcp.handle(message) == server_error
    assert fake.calls == [message]
    assert "fake-secret-token" not in json.dumps(mcp.handle(message))

    tool_error = {
        "jsonrpc": "2.0",
        "id": 7,
        "result": {
            "content": [{"type": "text", "text": "{\"error\":\"write_disabled\"}"}],
            "structuredContent": {"error": "write_disabled"},
            "isError": True,
        },
    }
    fake.response = tool_error
    assert mcp.handle(message) == tool_error

    notification = _rpc(
        "tools/call",
        {"name": "finance_get_week", "arguments": {}},
    )
    notification.pop("id")
    fake.calls.clear()
    assert mcp.handle(notification) is None
    assert fake.calls == []

    modern_error = stdio_server.MCPServer(FakeClient(tool_error))
    invalid = modern_error.handle(
        {
            "jsonrpc": "2.0",
            "id": 8,
            "method": "tools/list",
            "params": {
                "_meta": {
                    "io.modelcontextprotocol/protocolVersion": "2099-01-01",
                    "io.modelcontextprotocol/clientCapabilities": {},
                }
            },
        }
    )
    assert invalid["error"]["code"] == -32022
    assert modern_error.client.calls == []


def test_stdio_tools_list_falls_back_to_read_tools_without_token():
    class FakeClient:
        token = ""

        def mcp_post(self, _message):
            raise AssertionError("tools/list must not call /mcp without a token")

    mcp = stdio_server.MCPServer(FakeClient())
    response = mcp.handle(_rpc("tools/list"))
    assert [tool["name"] for tool in response["result"]["tools"]] == READ_NAMES


async def test_stdio_http_auth_errors_do_not_leak_token(sqlite_database, monkeypatch):
    monkeypatch.setattr(auth, "FINANCE_AGENT_TOKEN", TOKEN)
    async with _app_client() as client:
        wrong_token = "wrong-secret-token-value"
        stdio = _stdio_server(client, token=wrong_token)
        call_message = _rpc(
            "tools/call",
            {"name": "finance_list_categories", "arguments": {}},
            request_id=1,
        )
        failed_call = await asyncio.to_thread(stdio.handle, call_message)
        assert failed_call["result"]["isError"] is True
        assert failed_call["result"]["structuredContent"] == {
            "error": "invalid_agent_token",
            "status": 401,
        }
        assert wrong_token not in json.dumps(failed_call)

        failed_list = await asyncio.to_thread(stdio.handle, _rpc("tools/list"))
        assert failed_list["error"] == {
            "code": -32603,
            "message": "invalid_agent_token",
            "data": {"status": 401},
        }
        assert wrong_token not in json.dumps(failed_list)

    monkeypatch.setattr(auth, "FINANCE_AGENT_TOKEN", "")
    async with _app_client() as client:
        stdio = _stdio_server(client)
        unconfigured = await asyncio.to_thread(
            stdio.handle,
            _rpc(
                "tools/call",
                {"name": "finance_list_categories", "arguments": {}},
                request_id=2,
            ),
        )
        assert unconfigured["result"]["isError"] is True
        assert unconfigured["result"]["structuredContent"] == {
            "error": "integration_not_configured",
            "status": 503,
        }
        assert TOKEN not in json.dumps(unconfigured)


async def test_stdio_old_server_without_mcp_returns_clear_error(
    sqlite_database, monkeypatch
):
    monkeypatch.setattr(auth, "FINANCE_AGENT_TOKEN", TOKEN)
    monkeypatch.setattr(mcp_api, "FINANCE_MCP_HTTP_ENABLED", False)
    async with _app_client() as client:
        stdio = _stdio_server(client)
        call = await asyncio.to_thread(
            stdio.handle,
            _rpc(
                "tools/call",
                {"name": "finance_list_categories", "arguments": {}},
                request_id=1,
            ),
        )
        assert call["result"]["isError"] is True
        assert call["result"]["structuredContent"] == {
            "error": "mcp_not_available",
            "status": 404,
        }
        tools = await asyncio.to_thread(stdio.handle, _rpc("tools/list"))
        assert tools["error"] == {
            "code": -32603,
            "message": "mcp_not_available",
            "data": {"status": 404},
        }
        assert TOKEN not in json.dumps(call)
        assert TOKEN not in json.dumps(tools)


def test_finance_client_mcp_post_headers_body_and_url_policy(monkeypatch):
    with pytest.raises(ValueError, match="HTTPS"):
        stdio_server.FinanceClient("http://finance.example", "token")
    with pytest.raises(ValueError):
        stdio_server.FinanceClient("https://user:pass@finance.example", "token")

    captured = {}

    class Response:
        headers = {}

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self, _maximum):
            return b'{"jsonrpc":"2.0","id":1,"result":{}}'

    class Opener:
        def open(self, request, *, timeout):
            captured["request"] = request
            captured["timeout"] = timeout
            return Response()

    monkeypatch.setattr(stdio_server, "build_opener", lambda *_handlers: Opener())
    client = stdio_server.FinanceClient("https://finance.example", "mcp-secret-token")
    message = _rpc("ping")
    assert client.mcp_post(message) == {"jsonrpc": "2.0", "id": 1, "result": {}}
    unconfigured = stdio_server.FinanceClient("https://finance.example", "")
    with pytest.raises(stdio_server.FinanceAPIError, match="integration_not_configured"):
        unconfigured.mcp_post(message)
    request = captured["request"]
    assert request.get_method() == "POST"
    assert request.full_url == "https://finance.example/mcp"
    assert request.get_header("Authorization") == "Bearer mcp-secret-token"
    assert request.get_header("Content-type") == "application/json"
    assert json.loads(request.data.decode("utf-8")) == message
    assert captured["timeout"] == stdio_server.REQUEST_TIMEOUT_SECONDS
    assert "mcp-secret-token" not in request.full_url


@pytest.mark.parametrize("raw", [b"", b"not json", b"[]", b"\xff\xfe"])
def test_finance_client_mcp_post_rejects_invalid_response(monkeypatch, raw):
    class Response:
        headers = {}

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self, _maximum):
            return raw

    class Opener:
        def open(self, _request, *, timeout):
            return Response()

    monkeypatch.setattr(stdio_server, "build_opener", lambda *_handlers: Opener())
    client = stdio_server.FinanceClient("https://finance.example", "mcp-secret-token")
    with pytest.raises(stdio_server.FinanceAPIError, match="invalid_mcp_response"):
        client.mcp_post(_rpc("ping"))


async def test_finance_client_mcp_post_does_not_follow_redirects():
    hits = []

    async def redirect(_request):
        hits.append("/mcp")
        return web.Response(status=302, headers={"Location": "/elsewhere"})

    async def elsewhere(_request):
        hits.append("/elsewhere")
        return web.json_response({"jsonrpc": "2.0", "id": 1, "result": {}})

    app = web.Application()
    app.router.add_post("/mcp", redirect)
    app.router.add_post("/elsewhere", elsewhere)
    async with TestClient(TestServer(app)) as client:
        base_url = str(client.make_url("/")).rstrip("/")
        finance = stdio_server.FinanceClient(base_url, "redirect-secret-token")
        with pytest.raises(stdio_server.FinanceTransportError) as raised:
            await asyncio.to_thread(finance.mcp_post, _rpc("ping"))
        assert "redirect-secret-token" not in str(raised.value)
    assert hits == ["/mcp"]


def test_stdio_transport_error_is_clear_no_token_and_no_retry(monkeypatch, caplog):
    calls = []

    class FailingOpener:
        def open(self, _request, *, timeout):
            calls.append(timeout)
            raise URLError("connection refused")

    monkeypatch.setattr(stdio_server, "build_opener", lambda *_handlers: FailingOpener())
    client = stdio_server.FinanceClient("https://finance.example", "leak-check-secret")
    stdio = stdio_server.MCPServer(client)
    with caplog.at_level(logging.WARNING, logger="finance_mcp.server"):
        failed_call = stdio.handle(
            _rpc(
                "tools/call",
                {"name": "finance_get_week", "arguments": {}},
                request_id=1,
            )
        )
        failed_list = stdio.handle(_rpc("tools/list", request_id=2))
    assert failed_call["result"]["isError"] is True
    assert failed_call["result"]["structuredContent"] == {
        "error": "finance_api_unreachable"
    }
    assert failed_list["error"] == {
        "code": -32603,
        "message": "finance_api_unreachable",
    }
    assert len(calls) == 2
    for payload in (failed_call, failed_list):
        assert "leak-check-secret" not in json.dumps(payload)
    assert "leak-check-secret" not in caplog.text


def test_stdio_invalid_proxy_response_and_error_codes(caplog):
    class FakeClient:
        token = "also-secret"

        def __init__(self, result=None, exc=None):
            self.result = result
            self.exc = exc

        def mcp_post(self, _message):
            if self.exc is not None:
                raise self.exc
            return self.result

    message = _rpc(
        "tools/call",
        {"name": "finance_get_week", "arguments": {}},
        request_id=3,
    )
    invalid = stdio_server.MCPServer(FakeClient(result=[]))
    response = invalid.handle(message)
    assert response["result"]["isError"] is True
    assert response["result"]["structuredContent"] == {
        "error": "invalid_mcp_response"
    }
    invalid_list = invalid.handle(_rpc("tools/list", request_id=4))
    assert invalid_list["error"] == {
        "code": -32603,
        "message": "invalid_mcp_response",
    }

    weird = stdio_server.MCPServer(
        FakeClient(exc=stdio_server.FinanceAPIError(500, {"weird": "shape"}))
    )
    weird_list = weird.handle(_rpc("tools/list", request_id=5))
    assert weird_list["error"] == {
        "code": -32603,
        "message": "invalid_mcp_response",
        "data": {"status": 500},
    }


async def test_stdio_subprocess_logs_to_stderr_and_jsonrpc_only_to_stdout(
    sqlite_database, monkeypatch
):
    monkeypatch.setattr(auth, "FINANCE_AGENT_TOKEN", TOKEN)
    monkeypatch.setattr(mcp_api, "FINANCE_MCP_HTTP_ENABLED", False)
    async with _app_client() as client:
        request = _rpc(
            "tools/call",
            {"name": "finance_list_categories", "arguments": {}},
            request_id=1,
        )
        result = await asyncio.to_thread(
            subprocess.run,
            [sys.executable, "-m", "finance_mcp"],
            input=json.dumps(request) + "\n",
            capture_output=True,
            cwd=ROOT,
            env=_subprocess_env(client),
            text=True,
            encoding="utf-8",
        )
    assert result.returncode == 0, result.stderr
    lines = result.stdout.splitlines()
    assert len(lines) == 1
    payload = json.loads(lines[0])
    assert payload["jsonrpc"] == "2.0"
    assert payload["result"]["structuredContent"] == {
        "error": "mcp_not_available",
        "status": 404,
    }
    assert "Finance MCP proxy HTTP error status=404" in result.stderr
    assert TOKEN not in result.stdout
    assert TOKEN not in result.stderr


async def test_stdio_subprocess_proxies_new_reads_and_writes_with_replay(
    sqlite_database, monkeypatch
):
    monkeypatch.setattr(auth, "FINANCE_AGENT_TOKEN", TOKEN)
    monkeypatch.setattr(mcp_api, "FINANCE_MCP_WRITE_ENABLED", True)
    monkeypatch.setattr(mcp_operations, "effective_today", lambda: TODAY)
    create_request = _rpc(
        "tools/call",
        {
            "name": "finance_create_operation",
            "arguments": _create_arguments(),
        },
        request_id=3,
    )
    requests = [
        _rpc(
            "initialize",
            {
                "protocolVersion": "2025-11-25",
                "capabilities": {},
                "clientInfo": {"name": "test", "version": "1"},
            },
            request_id=1,
        ),
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        _rpc("tools/list", request_id=2),
        create_request,
        {**create_request, "id": 4},
        _rpc(
            "tools/call",
            {"name": "finance_get_operation", "arguments": {"id": 1}},
            request_id=5,
        ),
        _rpc(
            "tools/call",
            {"name": "finance_list_categories", "arguments": {}},
            request_id=6,
        ),
        _rpc(
            "tools/call",
            {"name": "unknown_tool", "arguments": {}},
            request_id=7,
        ),
    ]
    async with _app_client() as client:
        result = await asyncio.to_thread(
            subprocess.run,
            [sys.executable, "-m", "finance_mcp"],
            input="\n".join(json.dumps(item) for item in requests) + "\n",
            capture_output=True,
            cwd=ROOT,
            env=_subprocess_env(client),
            text=True,
            encoding="utf-8",
        )
        pool = connection.get_pool()
        operations = await pool.fetchrow("SELECT count(*) AS count FROM operations")
    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    assert TOKEN not in result.stdout
    responses = [json.loads(line) for line in result.stdout.splitlines()]
    assert [item["id"] for item in responses] == [1, 2, 3, 4, 5, 6, 7]
    assert all(item["jsonrpc"] == "2.0" for item in responses)
    assert responses[0]["result"]["protocolVersion"] == "2025-11-25"
    assert [tool["name"] for tool in responses[1]["result"]["tools"]] == (
        READ_NAMES + WRITE_NAMES
    )
    created = responses[2]["result"]["structuredContent"]
    assert created["created"] is True
    assert created["replayed"] is False
    replayed = responses[3]["result"]["structuredContent"]
    assert replayed["replayed"] is True
    assert replayed["operation"]["id"] == created["operation"]["id"]
    assert responses[4]["result"]["structuredContent"]["id"] == created["operation"]["id"]
    assert responses[5]["result"]["structuredContent"]["expense"]
    assert responses[6]["error"]["code"] == -32601
    assert operations["count"] == 1
