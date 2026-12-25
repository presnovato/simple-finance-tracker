import json
from datetime import date
from decimal import Decimal

import pytest
from aiohttp.test_utils import TestClient, TestServer

from finance_bot.api import auth
from finance_bot.api import mcp as mcp_api
from finance_bot.api.routes import integrations as routes
from finance_bot.api.server import create_app
from finance_bot.database import connection, queries

TOKEN = "finance-test-token"
AUTH_HEADERS = {"Authorization": f"Bearer {TOKEN}"}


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


async def _insert(
    op_date: date,
    type_: str,
    amount: str,
    *,
    category: str | None = None,
    comment: str | None = None,
    account: str | None = None,
    note: str | None = None,
    needs_review: bool = False,
    transfer_direction: str | None = None,
) -> int:
    op_id = await queries.insert_operation(
        op_date, type_, Decimal(amount), category, comment, account,
        "mcp-test", needs_review, transfer_direction,
    )
    if note is not None:
        await connection.get_pool().execute(
            "UPDATE operations SET note = ? WHERE id = ?", note, op_id
        )
    return op_id


def _client():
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


async def _post_mcp(
    client,
    payload,
    *,
    headers=None,
    data=None,
):
    request_headers = {"Content-Type": "application/json", **(headers or {})}
    if data is None:
        body = json.dumps(payload)
    else:
        body = data
    return await client.post("/mcp", data=body, headers=request_headers)


def _padded_ping(total_bytes: int) -> bytes:
    prefix = '{"jsonrpc":"2.0","id":1,"method":"ping","p":"'
    suffix = '"}'
    return (
        prefix + "a" * (total_bytes - len(prefix) - len(suffix)) + suffix
    ).encode("ascii")


async def test_mcp_auth_fail_closed_and_separate_from_tma(monkeypatch):
    monkeypatch.setattr(auth, "FINANCE_AGENT_TOKEN", TOKEN)
    async with _client() as client:
        missing = await _post_mcp(
            client, _rpc("tools/call", {"name": "finance_get_week", "arguments": {}})
        )
        wrong = await _post_mcp(
            client,
            _rpc("ping"),
            headers={"Authorization": "Bearer wrong"},
        )
        tma_scheme = await _post_mcp(
            client,
            _rpc("ping"),
            headers={"Authorization": f"tma {TOKEN}"},
        )
        empty_bearer = await _post_mcp(
            client,
            _rpc("ping"),
            headers={"Authorization": "Bearer "},
        )
        agent_on_tma = await client.post(
            "/api/operations",
            json={"op_date": "2026-09-28", "type": "расход", "amount": "1"},
            headers=AUTH_HEADERS,
        )
        assert missing.status == 401
        assert (await missing.json()) == {"error": "invalid_agent_token"}
        assert wrong.status == 401
        assert tma_scheme.status == 401
        assert empty_bearer.status == 401
        assert agent_on_tma.status == 401

    monkeypatch.setattr(auth, "FINANCE_AGENT_TOKEN", "")
    async with _client() as client:
        unconfigured = await _post_mcp(client, _rpc("ping"), headers=AUTH_HEADERS)
        assert unconfigured.status == 503
        assert (await unconfigured.json()) == {"error": "integration_not_configured"}


async def test_mcp_is_not_tma_catch_all(monkeypatch):
    monkeypatch.setattr(auth, "FINANCE_AGENT_TOKEN", TOKEN)
    async with _client() as client:
        post = await _post_mcp(client, _rpc("ping"))
        get = await client.get("/mcp", headers=AUTH_HEADERS)
        assert post.status == 401
        assert post.content_type == "application/json"
        assert "<html" not in (await post.text()).lower()
        assert get.status == 405


async def test_mcp_disabled_returns_404_and_other_routes_work(
    sqlite_database, monkeypatch
):
    monkeypatch.setattr(auth, "FINANCE_AGENT_TOKEN", TOKEN)
    monkeypatch.setattr(mcp_api, "FINANCE_MCP_HTTP_ENABLED", False)
    async with _client() as client:
        post = await _post_mcp(client, _rpc("ping"), headers=AUTH_HEADERS)
        get = await client.get("/mcp", headers=AUTH_HEADERS)
        delete = await client.delete("/mcp", headers=AUTH_HEADERS)
        health = await client.get("/health")
        snapshot = await client.get(
            "/api/integrations/finance/snapshot", headers=AUTH_HEADERS
        )
        assert post.status == 404
        assert get.status == 404
        assert delete.status == 404
        assert health.status in {200, 503}
        assert "status" in await health.json()
        assert snapshot.status == 200


async def test_mcp_origin_rules(monkeypatch):
    monkeypatch.setattr(auth, "FINANCE_AGENT_TOKEN", TOKEN)
    monkeypatch.setattr(
        mcp_api, "FINANCE_MCP_ALLOWED_ORIGINS", ("https://allowed.example",)
    )
    async with _client() as client:
        foreign = await _post_mcp(
            client, _rpc("ping"), headers={**AUTH_HEADERS, "Origin": "https://evil.example"}
        )
        allowed = await _post_mcp(
            client,
            _rpc("ping"),
            headers={**AUTH_HEADERS, "Origin": "https://allowed.example"},
        )
        no_origin = await _post_mcp(client, _rpc("ping"), headers=AUTH_HEADERS)
        assert foreign.status == 403
        assert (await foreign.json()) == {"error": "origin_not_allowed"}
        assert allowed.status == 200
        assert no_origin.status == 200

    monkeypatch.setattr(mcp_api, "FINANCE_MCP_ALLOWED_ORIGINS", ())
    async with _client() as client:
        foreign = await _post_mcp(
            client, _rpc("ping"), headers={**AUTH_HEADERS, "Origin": "https://allowed.example"}
        )
        no_origin = await _post_mcp(client, _rpc("ping"), headers=AUTH_HEADERS)
        assert foreign.status == 403
        assert no_origin.status == 200


async def test_mcp_rejects_bad_http_inputs(monkeypatch):
    monkeypatch.setattr(auth, "FINANCE_AGENT_TOKEN", TOKEN)
    headers = {**AUTH_HEADERS, "Content-Type": "application/json"}
    async with _client() as client:
        get = await client.get("/mcp", headers=AUTH_HEADERS)
        delete = await client.delete("/mcp", headers=AUTH_HEADERS)
        wrong_type = await client.post(
            "/mcp",
            data=json.dumps(_rpc("ping")),
            headers={**AUTH_HEADERS, "Content-Type": "text/plain"},
        )
        too_large = await _post_mcp(
            client, None, headers=AUTH_HEADERS, data=b" " * (64 * 1024 + 1)
        )
        exact_limit = await _post_mcp(
            client, None, headers=AUTH_HEADERS, data=_padded_ping(64 * 1024)
        )
        over_limit = await _post_mcp(
            client, None, headers=AUTH_HEADERS, data=_padded_ping(64 * 1024 + 1)
        )

        async def chunked_body():
            yield b" " * (64 * 1024 + 1)

        chunked = await client.post(
            "/mcp",
            data=chunked_body(),
            headers=headers,
        )
        bad_json = await _post_mcp(
            client, None, headers=AUTH_HEADERS, data=b"not json"
        )
        bad_utf8 = await _post_mcp(
            client, None, headers=AUTH_HEADERS, data=b"\xff\xfe"
        )
        batch = await _post_mcp(
            client,
            [_rpc("ping")],
            headers=AUTH_HEADERS,
        )
        scalar = await _post_mcp(client, 42, headers=AUTH_HEADERS)
        bad_version = await _post_mcp(
            client,
            _rpc("ping"),
            headers={**AUTH_HEADERS, "MCP-Protocol-Version": "1999-01-01"},
        )
        legacy_version = await _post_mcp(
            client,
            _rpc("ping"),
            headers={**AUTH_HEADERS, "MCP-Protocol-Version": "2025-06-18"},
        )
        modern_version = await _post_mcp(
            client,
            _modern_message("ping"),
            headers={**AUTH_HEADERS, "MCP-Protocol-Version": "2026-07-28"},
        )
        charset = await client.post(
            "/mcp",
            data=json.dumps(_rpc("ping")),
            headers={**AUTH_HEADERS, "Content-Type": "application/json; charset=utf-8"},
        )
        notification = await _post_mcp(
            client,
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            headers=AUTH_HEADERS,
        )

        assert get.status == 405
        assert delete.status == 405
        assert wrong_type.status == 415
        assert too_large.status == 413
        assert chunked.status == 413
        assert exact_limit.status == 200
        assert over_limit.status == 413
        assert bad_json.status == 400
        assert (await bad_json.json())["error"]["code"] == -32700
        assert bad_utf8.status == 400
        assert (await bad_utf8.json())["error"]["code"] == -32700
        assert batch.status == 400
        assert (await batch.json())["error"]["code"] == -32600
        assert scalar.status == 400
        assert (await scalar.json())["error"]["code"] == -32600
        assert bad_version.status == 400
        assert (await bad_version.json()) == {"error": "unsupported_protocol_version"}
        assert legacy_version.status == 200
        assert modern_version.status == 200
        assert charset.status == 200
        assert notification.status == 202
        assert await notification.read() == b""


async def test_mcp_protocol_methods_legacy_and_modern(monkeypatch):
    monkeypatch.setattr(auth, "FINANCE_AGENT_TOKEN", TOKEN)
    async with _client() as client:
        initialized = await _post_mcp(
            client,
            _rpc(
                "initialize",
                {
                    "protocolVersion": "2025-11-25",
                    "capabilities": {},
                    "clientInfo": {"name": "test", "version": "1"},
                },
            ),
            headers=AUTH_HEADERS,
        )
        legacy_list = await _post_mcp(
            client, _rpc("tools/list"), headers=AUTH_HEADERS
        )
        discovered = await _post_mcp(
            client, _modern_message("server/discover"), headers=AUTH_HEADERS
        )
        modern_list = await _post_mcp(
            client, _modern_message("tools/list"), headers=AUTH_HEADERS
        )
        unsupported = await _post_mcp(
            client,
            _rpc("tools/list", {
                "_meta": {
                    "io.modelcontextprotocol/protocolVersion": "2099-01-01",
                    "io.modelcontextprotocol/clientCapabilities": {},
                },
            }),
            headers=AUTH_HEADERS,
        )
        assert initialized.status == 200
        payload = await initialized.json()
        assert payload["result"]["protocolVersion"] == "2025-11-25"
        assert payload["result"]["capabilities"] == {"tools": {"listChanged": False}}
        assert payload["result"]["serverInfo"] == {
            "name": "finance-tracker",
            "version": "0.1.0",
        }
        for response, modern in ((legacy_list, False), (modern_list, True)):
            assert response.status == 200
            result = (await response.json())["result"]
            if modern:
                assert result["resultType"] == "complete"
            tools = result["tools"]
            assert [tool["name"] for tool in tools] == [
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
            assert all(tool["inputSchema"]["additionalProperties"] is False for tool in tools)
            assert all(tool["annotations"]["readOnlyHint"] is True for tool in tools)
        assert discovered.status == 200
        discover_result = (await discovered.json())["result"]
        assert discover_result["resultType"] == "complete"
        assert discover_result["supportedVersions"] == ["2026-07-28"]
        assert unsupported.status == 200
        assert (await unsupported.json())["error"]["code"] == -32022


async def test_mcp_bad_tool_requests_are_reported(monkeypatch):
    monkeypatch.setattr(auth, "FINANCE_AGENT_TOKEN", TOKEN)
    async with _client() as client:
        unknown = await _post_mcp(
            client,
            _rpc("tools/call", {"name": "finance_unknown", "arguments": {}}),
            headers=AUTH_HEADERS,
        )
        missing_name = await _post_mcp(
            client, _rpc("tools/call", {"arguments": {}}), headers=AUTH_HEADERS
        )
        user_id = await _post_mcp(
            client,
            _rpc(
                "tools/call",
                {
                    "name": "finance_get_week",
                    "arguments": {"week_start": "2026-09-21", "user_id": 1},
                },
            ),
            headers=AUTH_HEADERS,
        )
        bad_date = await _post_mcp(
            client,
            _rpc(
                "tools/call",
                {
                    "name": "finance_get_week",
                    "arguments": {"week_start": "20260921"},
                },
            ),
            headers=AUTH_HEADERS,
        )
        not_monday = await _post_mcp(
            client,
            _rpc(
                "tools/call",
                {
                    "name": "finance_get_week",
                    "arguments": {"week_start": "2026-09-22"},
                },
            ),
            headers=AUTH_HEADERS,
        )
        future = await _post_mcp(
            client,
            _rpc(
                "tools/call",
                {
                    "name": "finance_get_week",
                    "arguments": {"week_start": "2099-01-05"},
                },
            ),
            headers=AUTH_HEADERS,
        )
        bad_range = await _post_mcp(
            client,
            _rpc(
                "tools/call",
                {
                    "name": "finance_list_operations",
                    "arguments": {
                        "date_from": "2026-09-30",
                        "date_to": "2026-09-01",
                    },
                },
            ),
            headers=AUTH_HEADERS,
        )
        too_wide = await _post_mcp(
            client,
            _rpc(
                "tools/call",
                {
                    "name": "finance_list_operations",
                    "arguments": {
                        "date_from": "2026-09-01",
                        "date_to": "2026-10-02",
                    },
                },
            ),
            headers=AUTH_HEADERS,
        )
        bad_type = await _post_mcp(
            client,
            _rpc(
                "tools/call",
                {
                    "name": "finance_list_operations",
                    "arguments": {
                        "date_from": "2026-09-01",
                        "date_to": "2026-09-02",
                        "type": "перевод?",
                    },
                },
            ),
            headers=AUTH_HEADERS,
        )
        bad_bool = await _post_mcp(
            client,
            _rpc(
                "tools/call",
                {
                    "name": "finance_list_operations",
                    "arguments": {
                        "date_from": "2026-09-01",
                        "date_to": "2026-09-02",
                        "needs_review": "true",
                    },
                },
            ),
            headers=AUTH_HEADERS,
        )
        empty_type = await _post_mcp(
            client,
            _rpc(
                "tools/call",
                {
                    "name": "finance_list_operations",
                    "arguments": {
                        "date_from": "2026-09-01",
                        "date_to": "2026-09-02",
                        "type": " ",
                    },
                },
            ),
            headers=AUTH_HEADERS,
        )
        bad_cursor = await _post_mcp(
            client,
            _rpc(
                "tools/call",
                {
                    "name": "finance_list_operations",
                    "arguments": {
                        "date_from": "2026-09-01",
                        "date_to": "2026-09-02",
                        "cursor": "not-a-cursor",
                    },
                },
            ),
            headers=AUTH_HEADERS,
        )
        assert unknown.status == 200
        assert (await unknown.json())["error"]["code"] == -32601
        assert missing_name.status == 200
        assert (await missing_name.json())["error"]["code"] == -32602

        for response, detail_part in (
            (user_id, "unexpected argument"),
            (bad_date, "YYYY-MM-DD"),
            (not_monday, "понедельник"),
            (future, "будущую неделю"),
            (bad_range, "date_from"),
            (too_wide, "31"),
            (bad_type, "тип"),
            (bad_bool, "boolean"),
            (empty_type, "non-empty"),
            (bad_cursor, "cursor"),
        ):
            payload = (await response.json())["result"]
            assert payload["isError"] is True
            assert detail_part in payload["structuredContent"]["detail"]
            assert json.loads(payload["content"][0]["text"]) == payload["structuredContent"]


async def test_mcp_reads_match_integration_routes_and_do_not_write(
    sqlite_database, monkeypatch
):
    monkeypatch.setattr(auth, "FINANCE_AGENT_TOKEN", TOKEN)
    monkeypatch.setattr(routes, "effective_today", lambda: date(2026, 9, 28))
    await _insert(
        date(2026, 9, 21), "расход", "120.50", category="Еда дома",
        needs_review=True,
    )
    await _insert(date(2026, 9, 27), "доход", "250", category="Услуги")
    await _insert(date(2026, 9, 22), "перевод", "10", transfer_direction="in")
    await _insert(date(2026, 9, 23), "перевод", "5", transfer_direction="out")
    deleted = await _insert(
        date(2026, 9, 27), "расход", "90", category="Еда вне дома"
    )
    await queries.delete_operation(deleted)

    pool = connection.get_pool()
    tables = ("operations", "weekly_budget_weeks", "api_idempotency")
    before_counts = {
        table: (await pool.fetchrow(f"SELECT count(*) AS c FROM {table}"))["c"]
        for table in tables
    }

    async with _client() as client:
        route_week = await client.get(
            "/api/integrations/finance/week?week_start=2026-09-21",
            headers=AUTH_HEADERS,
        )
        mcp_week = await _post_mcp(
            client,
            _rpc(
                "tools/call",
                {
                    "name": "finance_get_week",
                    "arguments": {"week_start": "2026-09-21"},
                },
            ),
            headers=AUTH_HEADERS,
        )
        route_default_week = await client.get(
            "/api/integrations/finance/week", headers=AUTH_HEADERS
        )
        mcp_default_week = await _post_mcp(
            client,
            _rpc(
                "tools/call",
                {"name": "finance_get_week", "arguments": {}},
            ),
            headers=AUTH_HEADERS,
        )
        route_snapshot = await client.get(
            "/api/integrations/finance/snapshot", headers=AUTH_HEADERS
        )
        mcp_snapshot = await _post_mcp(
            client,
            _rpc(
                "tools/call",
                {"name": "finance_get_snapshot", "arguments": {}},
            ),
            headers=AUTH_HEADERS,
        )
        route_operations = await client.get(
            "/api/integrations/finance/operations?date_from=2026-09-21"
            "&date_to=2026-09-27&type=%D1%80%D0%B0%D1%81%D1%85%D0%BE%D0%B4"
            "&category=%D0%95%D0%B4%D0%B0%20%D0%B4%D0%BE%D0%BC%D0%B0"
            "&needs_review=true",
            headers=AUTH_HEADERS,
        )
        mcp_operations_legacy = await _post_mcp(
            client,
            _rpc(
                "tools/call",
                {
                    "name": "finance_list_operations",
                    "arguments": {
                        "date_from": "2026-09-21",
                        "date_to": "2026-09-27",
                        "type": "расход",
                        "category": "Еда дома",
                        "needs_review": True,
                    },
                },
            ),
            headers=AUTH_HEADERS,
        )
        mcp_snapshot_modern = await _post_mcp(
            client,
            _modern_message(
                "tools/call",
                {"name": "finance_get_snapshot", "arguments": {}},
            ),
            headers=AUTH_HEADERS,
        )

        week_payload = await route_week.json()
        default_week_payload = await route_default_week.json()
        snapshot_payload = await route_snapshot.json()
        operations_payload = await route_operations.json()

        week_mcp_result = (await mcp_week.json())["result"]
        default_week_mcp_result = (await mcp_default_week.json())["result"]
        snapshot_mcp_result = (await mcp_snapshot.json())["result"]
        operations_mcp_result = (await mcp_operations_legacy.json())["result"]
        modern_result = (await mcp_snapshot_modern.json())["result"]

        assert route_week.status == 200
        assert week_payload == week_mcp_result["structuredContent"]
        assert json.loads(week_mcp_result["content"][0]["text"]) == week_payload
        assert default_week_payload == default_week_mcp_result["structuredContent"]
        assert route_snapshot.status == 200
        assert snapshot_payload == snapshot_mcp_result["structuredContent"]
        assert route_operations.status == 200
        assert operations_payload == operations_mcp_result["structuredContent"]
        assert operations_payload["items"][0]["amount"] == "120.50"
        assert modern_result["resultType"] == "complete"
        assert modern_result["structuredContent"] == snapshot_payload
        assert "isError" not in modern_result

    after_counts = {
        table: (await pool.fetchrow(f"SELECT count(*) AS c FROM {table}"))["c"]
        for table in tables
    }
    assert after_counts == before_counts


async def test_mcp_operations_pagination_matches_route(sqlite_database, monkeypatch):
    monkeypatch.setattr(auth, "FINANCE_AGENT_TOKEN", TOKEN)
    for day in range(1, 43):
        await _insert(
            date(2026, 9, 25), "расход", str(day), category="Еда дома"
        )
    async with _client() as client:
        route_first = await client.get(
            "/api/integrations/finance/operations?date_from=2026-09-25&date_to=2026-09-25",
            headers=AUTH_HEADERS,
        )
        mcp_first = await _post_mcp(
            client,
            _rpc(
                "tools/call",
                {
                    "name": "finance_list_operations",
                    "arguments": {
                        "date_from": "2026-09-25",
                        "date_to": "2026-09-25",
                    },
                },
            ),
            headers=AUTH_HEADERS,
        )
        first_payload = await route_first.json()
        first_mcp = (await mcp_first.json())["result"]["structuredContent"]
        assert first_payload == first_mcp
        assert len(first_payload["items"]) == 40
        cursor = first_payload["next_cursor"]
        assert cursor

        route_second = await client.get(
            "/api/integrations/finance/operations?date_from=2026-09-25"
            f"&date_to=2026-09-25&before={cursor}",
            headers=AUTH_HEADERS,
        )
        mcp_second = await _post_mcp(
            client,
            _rpc(
                "tools/call",
                {
                    "name": "finance_list_operations",
                    "arguments": {
                        "date_from": "2026-09-25",
                        "date_to": "2026-09-25",
                        "cursor": cursor,
                    },
                },
            ),
            headers=AUTH_HEADERS,
        )
        second_payload = await route_second.json()
        second_mcp = (await mcp_second.json())["result"]["structuredContent"]
        assert second_payload == second_mcp
        assert len(second_payload["items"]) == 2
        assert second_payload["next_cursor"] is None


async def test_mcp_rate_limit_60_per_minute_and_resets(monkeypatch):
    monkeypatch.setattr(auth, "FINANCE_AGENT_TOKEN", TOKEN)
    now = {"value": 1000.0}
    monkeypatch.setattr(mcp_api, "monotonic", lambda: now["value"])
    async with _client() as client:
        for _ in range(60):
            response = await _post_mcp(client, _rpc("ping"), headers=AUTH_HEADERS)
            assert response.status == 200
        limited = await _post_mcp(client, _rpc("ping"), headers=AUTH_HEADERS)
        assert limited.status == 429
        assert (await limited.json()) == {"error": "rate_limited"}

        now["value"] += 59.9
        still_limited = await _post_mcp(client, _rpc("ping"), headers=AUTH_HEADERS)
        assert still_limited.status == 429

        now["value"] += 0.1
        for _ in range(60):
            response = await _post_mcp(client, _rpc("ping"), headers=AUTH_HEADERS)
            assert response.status == 200
        limited_again = await _post_mcp(client, _rpc("ping"), headers=AUTH_HEADERS)
        assert limited_again.status == 429


async def test_mcp_rate_limit_applies_to_unauthenticated_requests(monkeypatch):
    monkeypatch.setattr(auth, "FINANCE_AGENT_TOKEN", TOKEN)
    monkeypatch.setattr(mcp_api, "monotonic", lambda: 1000.0)
    async with _client() as client:
        for _ in range(60):
            response = await _post_mcp(client, _rpc("ping"), headers={"Authorization": "Bearer wrong"})
            assert response.status == 401
        limited = await _post_mcp(client, _rpc("ping"), headers={"Authorization": "Bearer wrong"})
        assert limited.status == 429


async def test_mcp_rejects_non_ascii_bearer_as_unauthorized(monkeypatch):
    monkeypatch.setattr(auth, "FINANCE_AGENT_TOKEN", TOKEN)
    async with _client() as client:
        response = await _post_mcp(client, _rpc("ping"), headers={"Authorization": "Bearer тест"})
        assert response.status == 401
        assert (await response.json()) == {"error": "invalid_agent_token"}


async def test_mcp_notification_without_id_gets_202_and_is_not_executed(monkeypatch):
    monkeypatch.setattr(auth, "FINANCE_AGENT_TOKEN", TOKEN)
    called = []

    async def fake_week(week_start):
        called.append(week_start)
        return {}

    monkeypatch.setattr(mcp_api, "mcp_week_result", fake_week)
    async with _client() as client:
        for method, params in (
            ("tools/list", None),
            ("tools/call", {"name": "finance_get_week", "arguments": {}}),
            ("initialize", {"protocolVersion": "2025-11-25"}),
        ):
            message = {"jsonrpc": "2.0", "method": method}
            if params is not None:
                message["params"] = params
            response = await _post_mcp(client, message, headers=AUTH_HEADERS)
            assert response.status == 202
            assert await response.read() == b""
        assert called == []


async def test_mcp_rejects_malformed_json_rpc_object(monkeypatch):
    monkeypatch.setattr(auth, "FINANCE_AGENT_TOKEN", TOKEN)
    async with _client() as client:
        for message in ({}, {"id": 1, "method": "ping"}, {"jsonrpc": "2.0", "id": 1}):
            response = await _post_mcp(client, message, headers=AUTH_HEADERS)
            assert response.status == 400
            assert (await response.json())["error"]["code"] == -32600
