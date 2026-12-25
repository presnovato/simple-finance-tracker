import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from finance_bot.mcp_protocol import (
    LEGACY_PROTOCOL_VERSIONS,
    MODERN_PROTOCOL_VERSION,
    MCPServer,
)
from finance_mcp import server as stdio_server


ROOT = Path(__file__).resolve().parents[1]
TOOLS = [{"name": "echo", "inputSchema": {"type": "object"}}]


def _modern_message(method, request_id=1, params=None, *, version=MODERN_PROTOCOL_VERSION):
    value = dict(params or {})
    value["_meta"] = {
        "io.modelcontextprotocol/protocolVersion": version,
        "io.modelcontextprotocol/clientCapabilities": {},
    }
    return {
        "jsonrpc": "2.0",
        "id": request_id,
        "method": method,
        "params": value,
    }


def test_protocol_import_has_no_env_or_database_side_effects():
    env = dict(os.environ)
    for key in (
        "BOT_TOKEN",
        "ALLOWED_USER_ID",
        "FINANCE_AGENT_TOKEN",
        "FINANCE_API_URL",
        "DB_PATH",
    ):
        env.pop(key, None)
    script = (
        "import sys\n"
        "import finance_bot.mcp_protocol as protocol\n"
        "assert 'finance_bot.config' not in sys.modules\n"
        "assert 'finance_bot.database' not in sys.modules\n"
        "print(protocol.MODERN_PROTOCOL_VERSION)\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == MODERN_PROTOCOL_VERSION


def test_modern_protocol_version_errors_and_metadata_validation():
    server = MCPServer(TOOLS, lambda _name, _arguments: {})
    unsupported = server.handle(_modern_message("tools/list", version="2099-01-01"))
    assert unsupported == {
        "jsonrpc": "2.0",
        "id": 1,
        "error": {
            "code": -32022,
            "message": "Unsupported protocol version",
            "data": {
                "supported": [MODERN_PROTOCOL_VERSION],
                "requested": "2099-01-01",
            },
        },
    }

    missing_version = server.handle({
        "jsonrpc": "2.0",
        "id": 2,
        "method": "tools/list",
        "params": {
            "_meta": {
                "io.modelcontextprotocol/clientCapabilities": {},
            }
        },
    })
    assert missing_version["error"]["code"] == -32602
    assert "protocolVersion is required" in missing_version["error"]["message"]

    missing_capabilities = server.handle({
        "jsonrpc": "2.0",
        "id": 3,
        "method": "tools/list",
        "params": {
            "_meta": {
                "io.modelcontextprotocol/protocolVersion": MODERN_PROTOCOL_VERSION,
            }
        },
    })
    assert missing_capabilities["error"]["code"] == -32602
    assert "clientCapabilities is required" in missing_capabilities["error"]["message"]

    for request_id, params, expected in (
        (4, ["not", "an", "object"], "params must be an object"),
        (5, {"_meta": "not-an-object"}, "_meta must be an object"),
        (
            6,
            {"_meta": {"io.modelcontextprotocol/protocolVersion": 123}},
            "_meta.io.modelcontextprotocol/protocolVersion is required",
        ),
    ):
        response = server.handle({
            "jsonrpc": "2.0",
            "id": request_id,
            "method": "tools/list",
            "params": params,
        })
        assert response["error"]["code"] == -32602
        assert response["error"]["message"] == expected

    # Legacy metadata without per-request protocol fields stays valid.
    legacy_meta = server.handle({
        "jsonrpc": "2.0",
        "id": 7,
        "method": "tools/list",
        "params": {"_meta": {"progressToken": "token"}},
    })
    assert legacy_meta["result"]["tools"] == TOOLS


def test_legacy_initialize_and_discovery_versions():
    server = MCPServer(TOOLS, lambda _name, _arguments: {})
    for version in sorted(LEGACY_PROTOCOL_VERSIONS):
        response = server.handle({
            "jsonrpc": "2.0",
            "id": version,
            "method": "initialize",
            "params": {"protocolVersion": version},
        })
        assert response["result"]["protocolVersion"] == version

    unsupported = server.handle({
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {"protocolVersion": MODERN_PROTOCOL_VERSION},
    })
    assert unsupported["error"]["code"] == -32602
    assert "2025-11-25" in unsupported["error"]["message"]

    discover_without_metadata = server.handle({
        "jsonrpc": "2.0",
        "id": 2,
        "method": "server/discover",
    })
    assert discover_without_metadata["error"] == {
        "code": -32602,
        "message": "modern request metadata is required",
    }

    discover = server.handle(_modern_message("server/discover", 3))
    assert discover["result"]["supportedVersions"] == [MODERN_PROTOCOL_VERSION]
    assert discover["result"]["resultType"] == "complete"


def test_ping_shutdown_notifications_and_unknown_methods():
    server = MCPServer(TOOLS, lambda _name, _arguments: {})
    assert server.handle({"jsonrpc": "2.0", "id": 1, "method": "ping"})["result"] == {}
    assert server.handle(_modern_message("ping", 2))["result"] == {
        "resultType": "complete"
    }
    assert server.handle({"jsonrpc": "2.0", "method": "ping"}) is None
    assert server.handle({
        "jsonrpc": "2.0", "method": "notifications/initialized"
    }) is None
    assert server.handle({
        "jsonrpc": "2.0", "method": "notifications/cancelled"
    }) is None

    assert server.handle({"jsonrpc": "2.0", "id": 3, "method": "shutdown"}) == {
        "jsonrpc": "2.0",
        "id": 3,
        "result": None,
    }
    assert server.shutdown_requested is True
    modern_shutdown = server.handle(_modern_message("shutdown", 4))
    assert modern_shutdown["result"] == {"resultType": "complete"}

    unknown_request = server.handle({
        "jsonrpc": "2.0", "id": 5, "method": "unknown/method"
    })
    assert unknown_request["error"] == {
        "code": -32601,
        "message": "method not found: unknown/method",
    }
    assert server.handle({"jsonrpc": "2.0", "method": "unknown/method"}) is None


def test_tools_list_and_call_validation():
    server = MCPServer(TOOLS, lambda name, arguments: {"name": name, "arguments": arguments})
    legacy_list = server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert legacy_list["result"] == {"tools": TOOLS}
    modern_list = server.handle(_modern_message("tools/list", 2))
    assert modern_list["result"] == {"resultType": "complete", "tools": TOOLS}

    missing_name = server.handle({
        "jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {}
    })
    assert missing_name["error"] == {
        "code": -32602,
        "message": "tool name is required",
    }

    unknown_tool = server.handle({
        "jsonrpc": "2.0",
        "id": 4,
        "method": "tools/call",
        "params": {"name": "missing", "arguments": {}},
    })
    assert unknown_tool["error"] == {
        "code": -32601,
        "message": "unknown tool: missing",
    }

    bad_arguments = server.handle({
        "jsonrpc": "2.0",
        "id": 5,
        "method": "tools/call",
        "params": {"name": "echo", "arguments": ["not", "an", "object"]},
    })
    assert bad_arguments["error"] == {
        "code": -32602,
        "message": "tool arguments must be an object",
    }

    called = server.handle(_modern_message(
        "tools/call",
        6,
        {"name": "echo", "arguments": {"value": 1}},
    ))
    assert called["result"]["resultType"] == "complete"
    assert called["result"]["structuredContent"] == {
        "name": "echo",
        "arguments": {"value": 1},
    }
    assert json.loads(called["result"]["content"][0]["text"]) == {
        "name": "echo",
        "arguments": {"value": 1},
    }


def test_non_object_tool_result_and_default_tool_errors(caplog):
    text_server = MCPServer(TOOLS, lambda _name, _arguments: "plain text")
    text_result = text_server.handle({
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": "echo", "arguments": {}},
    })["result"]
    assert text_result == {"content": [{"type": "text", "text": '"plain text"'}]}

    def invalid(_name, _arguments):
        raise ValueError("bad argument")

    error_server = MCPServer(TOOLS, invalid)
    validation = error_server.handle({
        "jsonrpc": "2.0",
        "id": 2,
        "method": "tools/call",
        "params": {"name": "echo", "arguments": {}},
    })["result"]
    assert validation["isError"] is True
    assert validation["structuredContent"] == {
        "error": "invalid_tool_request",
        "detail": "bad argument",
    }

    def crash(_name, _arguments):
        raise RuntimeError("secret details")

    with caplog.at_level("ERROR"):
        crashed = MCPServer(TOOLS, crash).handle({
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "echo", "arguments": {}},
        })["result"]
    assert crashed["isError"] is True
    assert crashed["structuredContent"] == {"error": "invalid_tool_request"}
    assert "secret details" not in crashed["content"][0]["text"]

    custom = MCPServer(
        TOOLS,
        lambda _name, _arguments: None,
        server_name="custom-server",
        server_version="9.9.9",
        instructions="custom instructions",
        tool_error=lambda exc: stdio_server._tool_error(exc),
    )
    initialized = custom.handle({
        "jsonrpc": "2.0",
        "id": 4,
        "method": "initialize",
        "params": {"protocolVersion": "2025-03-26"},
    })
    assert initialized["result"]["serverInfo"] == {
        "name": "custom-server",
        "version": "9.9.9",
    }
    assert initialized["result"]["instructions"] == "custom instructions"


@pytest.mark.asyncio
async def test_async_and_sync_tool_handlers():
    calls = []

    async def async_handler(name, arguments):
        calls.append((name, arguments))
        if name == "broken":
            raise ValueError("broken input")
        return {"ok": name, "arguments": arguments}

    async_server = MCPServer(
        [{"name": "echo"}, {"name": "broken"}],
        async_handler,
    )
    modern = await async_server.handle_async(_modern_message(
        "tools/call",
        1,
        {"name": "echo", "arguments": {"value": "x"}},
    ))
    assert modern["result"]["resultType"] == "complete"
    assert modern["result"]["structuredContent"] == {
        "ok": "echo",
        "arguments": {"value": "x"},
    }
    assert calls == [("echo", {"value": "x"})]

    failed = await async_server.handle_async({
        "jsonrpc": "2.0",
        "id": 2,
        "method": "tools/call",
        "params": {"name": "broken", "arguments": {}},
    })
    assert failed["result"]["isError"] is True
    assert failed["result"]["structuredContent"] == {
        "error": "invalid_tool_request",
        "detail": "broken input",
    }

    not_tool = await async_server.handle_async({
        "jsonrpc": "2.0", "id": 3, "method": "ping"
    })
    assert not_tool["result"] == {}

    sync_server = MCPServer(TOOLS, lambda name, arguments: {"name": name})
    sync_via_async = await sync_server.handle_async(_modern_message(
        "tools/call",
        4,
        {"name": "echo", "arguments": {}},
    ))
    assert sync_via_async["result"]["resultType"] == "complete"
    assert sync_via_async["result"]["structuredContent"] == {"name": "echo"}

    with pytest.raises(TypeError, match="async tool handler requires handle_async"):
        async_server.handle(_modern_message(
            "tools/call",
            5,
            {"name": "echo", "arguments": {}},
        ))


def test_stdio_bridge_uses_shared_protocol_without_local_protocol_logic():
    assert stdio_server.MODERN_PROTOCOL_VERSION is MODERN_PROTOCOL_VERSION
    assert stdio_server.LEGACY_PROTOCOL_VERSIONS is LEGACY_PROTOCOL_VERSIONS
    assert not hasattr(stdio_server, "_request_protocol_version")
    assert not hasattr(stdio_server, "_modern_rpc_error")
    assert not hasattr(stdio_server, "_modern_result")


def test_stdio_tool_error_mapping_for_api_transport_and_unexpected():
    api_error = stdio_server._tool_error(
        stdio_server.FinanceAPIError(503, "integration_not_configured")
    )
    assert api_error["structuredContent"] == {
        "error": "integration_not_configured",
        "status": 503,
    }
    assert api_error["isError"] is True

    transport_error = stdio_server._tool_error(
        stdio_server.FinanceTransportError("unreachable")
    )
    assert transport_error["structuredContent"] == {
        "error": "finance_api_unreachable"
    }

    unexpected = stdio_server._tool_error(RuntimeError("boom"))
    assert unexpected["structuredContent"] == {"error": "invalid_tool_request"}


def test_python_module_stdio_end_to_end_and_junk_framing():
    env = dict(os.environ)
    for key in (
        "BOT_TOKEN",
        "ALLOWED_USER_ID",
        "FINANCE_AGENT_TOKEN",
        "FINANCE_API_URL",
        "DB_PATH",
    ):
        env.pop(key, None)
    lines = [
        json.dumps({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-11-25",
                "capabilities": {},
                "clientInfo": {"name": "test", "version": "1"},
            },
        }),
        json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
        json.dumps({
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/list",
            "params": {"_meta": {"progressToken": 1}},
        }),
        "not json",
        "[1, 2]",
        json.dumps({
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {
                "name": "finance_get_week",
                "arguments": {"week_start": "2026-09-28"},
            },
        }),
        json.dumps({
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {"arguments": {}},
        }),
        json.dumps({
            "jsonrpc": "2.0",
            "id": 5,
            "method": "tools/call",
            "params": {"name": "unknown_tool", "arguments": {}},
        }),
        json.dumps({"jsonrpc": "2.0", "id": 6, "method": "ping"}),
        json.dumps({"jsonrpc": "2.0", "id": 7, "method": "shutdown"}),
    ]
    result = subprocess.run(
        [sys.executable, "-m", "finance_mcp"],
        input=("\n".join(lines) + "\n").encode("utf-8"),
        capture_output=True,
        cwd=ROOT,
        env=env,
    )
    assert result.returncode == 0, result.stderr.decode("utf-8", errors="replace")
    assert result.stderr == b""
    responses = [
        json.loads(line)
        for line in result.stdout.decode("utf-8").splitlines()
    ]
    assert [response["id"] for response in responses] == [
        1, 2, None, None, 3, 4, 5, 6, 7
    ]
    assert all(response["jsonrpc"] == "2.0" for response in responses)
    assert responses[0]["result"]["protocolVersion"] == "2025-11-25"
    assert [tool["name"] for tool in responses[1]["result"]["tools"]] == [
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
    assert responses[2]["error"]["code"] == -32700
    assert responses[3]["error"]["code"] == -32600
    assert responses[4]["result"]["isError"] is True
    assert responses[4]["result"]["structuredContent"] == {
        "error": "integration_not_configured"
    }
    assert responses[5]["error"]["code"] == -32602
    assert responses[6]["error"]["code"] == -32601
    assert responses[7]["result"] == {}
    assert responses[8]["result"] is None
