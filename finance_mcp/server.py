"""Dependency-free STDIO MCP bridge to the owner-only Finance Tracker MCP endpoint."""

from __future__ import annotations

import ipaddress
import json
import logging
import os
import socket
import sys
from datetime import date
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener

from . import __version__
from finance_bot.mcp_protocol import (
    LEGACY_PROTOCOL_VERSIONS as LEGACY_PROTOCOL_VERSIONS,
    MODERN_PROTOCOL_VERSION as MODERN_PROTOCOL_VERSION,
    MCPServer as ProtocolServer,
    _json_result,
    _rpc_error,
)
from finance_bot.mcp_tools import READ_TOOLS, WRITE_TOOLS

logger = logging.getLogger(__name__)
MAX_RESPONSE_BYTES = 1_048_576
REQUEST_TIMEOUT_SECONDS = 15

TOOLS = READ_TOOLS
_ALL_TOOL_NAMES = {tool["name"] for tool in READ_TOOLS + WRITE_TOOLS}
_PROXY_METHODS = {"tools/list", "tools/call"}


class FinanceAPIError(RuntimeError):
    def __init__(self, status: int | None, detail: object):
        self.status = status
        self.detail = detail
        super().__init__(str(detail))


class FinanceTransportError(RuntimeError):
    pass


def _is_loopback_host(hostname: str | None) -> bool:
    if not hostname:
        return False
    if hostname.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(hostname).is_loopback
    except ValueError:
        return False


class _NoRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise FinanceTransportError("redirects are not allowed for the Finance API")


class FinanceClient:
    def __init__(self, base_url: str | None = None, token: str | None = None):
        configured_url = base_url or os.getenv(
            "FINANCE_API_URL", "http://127.0.0.1:8080"
        )
        self.base_url = self._validate_base_url(configured_url)
        self.token = (
            token if token is not None else os.getenv("FINANCE_AGENT_TOKEN", "")
        ).strip()

    @staticmethod
    def _validate_base_url(value: str) -> str:
        normalized = value.strip().rstrip("/")
        try:
            parsed = urlparse(normalized)
            hostname = parsed.hostname
            parsed.port
        except ValueError as exc:
            raise ValueError("FINANCE_API_URL must be a valid absolute URL") from exc
        if parsed.scheme not in {"http", "https"} or not parsed.netloc or not hostname:
            raise ValueError("FINANCE_API_URL must be an absolute HTTP(S) URL")
        if parsed.username is not None or parsed.password is not None:
            raise ValueError("FINANCE_API_URL must not contain userinfo")
        if parsed.query or parsed.fragment:
            raise ValueError("FINANCE_API_URL must not contain a query or fragment")
        if parsed.scheme == "http" and not _is_loopback_host(hostname):
            raise ValueError("FINANCE_API_URL must use HTTPS outside loopback development")
        return normalized

    def _send(self, request: Request) -> bytes:
        try:
            with build_opener(_NoRedirectHandler()).open(
                request, timeout=REQUEST_TIMEOUT_SECONDS
            ) as response:
                length = response.headers.get("Content-Length")
                if length is not None:
                    try:
                        content_length = int(length)
                    except ValueError as exc:
                        raise FinanceAPIError(None, "invalid_api_response") from exc
                    if content_length > MAX_RESPONSE_BYTES:
                        raise FinanceAPIError(None, "response_too_large")
                raw = response.read(MAX_RESPONSE_BYTES + 1)
        except HTTPError as exc:
            raw = exc.read(MAX_RESPONSE_BYTES + 1)
            if len(raw) > MAX_RESPONSE_BYTES:
                raise FinanceAPIError(exc.code, "response_too_large") from exc
            try:
                detail = json.loads(raw.decode("utf-8", errors="replace"))
            except json.JSONDecodeError:
                detail = f"http_{exc.code}"
            raise FinanceAPIError(exc.code, detail) from exc
        except FinanceTransportError:
            raise
        except (OSError, URLError, socket.timeout, TimeoutError, HTTPException) as exc:
            raise FinanceTransportError("Finance Tracker API is unreachable") from exc
        if len(raw) > MAX_RESPONSE_BYTES:
            raise FinanceAPIError(None, "response_too_large")
        return raw

    def request(self, path: str, *, params: dict[str, str] | None = None) -> object:
        if not self.token:
            raise FinanceAPIError(None, "integration_not_configured")
        url = f"{self.base_url}{path}"
        if params:
            url = f"{url}?{urlencode(params)}"
        request = Request(
            url,
            headers={"Authorization": f"Bearer {self.token}", "Accept": "application/json"},
            method="GET",
        )
        raw = self._send(request)
        try:
            return json.loads(raw.decode("utf-8")) if raw else {}
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise FinanceAPIError(None, "invalid_api_response") from exc

    def mcp_post(self, message: dict) -> dict:
        if not self.token:
            raise FinanceAPIError(None, "integration_not_configured")
        request = Request(
            f"{self.base_url}/mcp",
            data=json.dumps(message, ensure_ascii=False).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {self.token}",
                "Accept": "application/json",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            raw = self._send(request)
        except FinanceAPIError as exc:
            if exc.status == 404:
                raise FinanceAPIError(404, "mcp_not_available") from exc
            raise
        if not raw:
            raise FinanceAPIError(None, "invalid_mcp_response")
        try:
            response = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise FinanceAPIError(None, "invalid_mcp_response") from exc
        if not isinstance(response, dict):
            raise FinanceAPIError(None, "invalid_mcp_response")
        return response


def _parse_date(value: object, name: str) -> date:
    if not isinstance(value, str):
        raise ValueError(f"{name} must be YYYY-MM-DD")
    try:
        parsed = date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"{name} must be YYYY-MM-DD") from exc
    if parsed.isoformat() != value:
        raise ValueError(f"{name} must be YYYY-MM-DD")
    return parsed


def call_tool(name: str, arguments: dict, client: FinanceClient) -> object:
    allowed = {
        "finance_get_week": {"week_start"},
        "finance_get_snapshot": set(),
        "finance_list_operations": {
            "date_from", "date_to", "type", "category", "needs_review", "cursor"
        },
    }
    if name not in allowed:
        raise ValueError("unknown tool")
    extra = set(arguments) - allowed[name]
    if extra:
        raise ValueError("unexpected argument")

    if name == "finance_get_week":
        start_text = arguments.get("week_start")
        params = {}
        if start_text is not None:
            start = _parse_date(start_text, "week_start")
            if start.weekday() != 0:
                raise ValueError("week_start must be a Monday")
            params["week_start"] = start.isoformat()
        return client.request("/api/integrations/finance/week", params=params)

    if name == "finance_get_snapshot":
        return client.request("/api/integrations/finance/snapshot")

    start = _parse_date(arguments.get("date_from"), "date_from")
    end = _parse_date(arguments.get("date_to"), "date_to")
    if start > end:
        raise ValueError("date_from must not be after date_to")
    if (end - start).days + 1 > 31:
        raise ValueError("date range must not exceed 31 days")
    needs_review = arguments.get("needs_review")
    if needs_review is not None and not isinstance(needs_review, bool):
        raise ValueError("needs_review must be a boolean")
    params = {"date_from": start.isoformat(), "date_to": end.isoformat()}
    for key in ("type", "category"):
        value = arguments.get(key)
        if value is not None:
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{key} must be a non-empty string")
            params[key] = value
    cursor = arguments.get("cursor")
    if cursor is not None:
        if not isinstance(cursor, str) or not cursor.strip():
            raise ValueError("cursor must be a non-empty string")
        params["before"] = cursor
    if needs_review is not None:
        params["needs_review"] = "true" if needs_review else "false"
    return client.request("/api/integrations/finance/operations", params=params)


def _api_error_code(detail: object) -> object:
    if isinstance(detail, dict) and isinstance(detail.get("error"), str):
        return detail["error"]
    return detail


def _tool_error(exc: Exception) -> dict:
    if isinstance(exc, FinanceAPIError):
        value = {"error": _api_error_code(exc.detail)}
        if exc.status is not None:
            value["status"] = exc.status
    elif isinstance(exc, FinanceTransportError):
        value = {"error": "finance_api_unreachable"}
    elif isinstance(exc, ValueError):
        value = {"error": "invalid_tool_request", "detail": str(exc)}
    else:
        logger.exception("Finance MCP tool failed")
        value = {"error": "invalid_tool_request"}
    return _json_result(value, is_error=True)


def _proxy_list_error(
    request_id: object, exc: FinanceAPIError | FinanceTransportError
) -> dict:
    if isinstance(exc, FinanceTransportError):
        return _rpc_error(request_id, -32603, "finance_api_unreachable")
    code = _api_error_code(exc.detail)
    message = code if isinstance(code, str) else "invalid_mcp_response"
    error = {"code": -32603, "message": message}
    if exc.status is not None:
        error["data"] = {"status": exc.status}
    return {"jsonrpc": "2.0", "id": request_id, "error": error}


class MCPServer(ProtocolServer):
    def __init__(self, client: FinanceClient | None = None):
        self.client = client or FinanceClient()
        super().__init__(
            READ_TOOLS,
            self._call_tool,
            server_version=__version__,
            tool_error=_tool_error,
            tool_names=_ALL_TOOL_NAMES,
        )

    def _supports_mcp_post(self) -> bool:
        return callable(getattr(self.client, "mcp_post", None))

    def _proxy_tools_list(self) -> bool:
        return self._supports_mcp_post() and bool(getattr(self.client, "token", ""))

    def _call_tool(self, name: str, arguments: dict) -> object:
        return call_tool(name, arguments, self.client)

    def _log_proxy_failure(self, exc: FinanceAPIError | FinanceTransportError) -> None:
        if isinstance(exc, FinanceTransportError):
            logger.warning("Finance MCP proxy transport failure")
        elif exc.status is not None:
            logger.warning("Finance MCP proxy HTTP error status=%s", exc.status)

    def _proxy_failure(
        self,
        exc: FinanceAPIError | FinanceTransportError,
        request_id: object,
        modern: bool,
        *,
        is_tool: bool,
    ) -> dict:
        self._log_proxy_failure(exc)
        if is_tool:
            return self._tool_response(request_id, modern, _tool_error(exc))
        return _proxy_list_error(request_id, exc)

    def _proxy(
        self, message: dict, request_id: object, modern: bool, *, is_tool: bool
    ) -> dict:
        try:
            response = self.client.mcp_post(message)
        except (FinanceAPIError, FinanceTransportError) as exc:
            return self._proxy_failure(exc, request_id, modern, is_tool=is_tool)
        if not isinstance(response, dict):
            return self._proxy_failure(
                FinanceAPIError(None, "invalid_mcp_response"),
                request_id,
                modern,
                is_tool=is_tool,
            )
        return response

    def handle(self, message: dict) -> dict | None:
        if (
            isinstance(message, dict)
            and message.get("method") in _PROXY_METHODS
            and self._supports_mcp_post()
        ):
            prepared = self._prepare(message)
            if isinstance(prepared, tuple):
                request_id, _name, _arguments, modern = prepared
                if "id" not in message:
                    return None
                return self._proxy(message, request_id, modern, is_tool=True)
            if (
                message.get("method") == "tools/list"
                and isinstance(prepared, dict)
                and "error" not in prepared
                and self._proxy_tools_list()
            ):
                return self._proxy(message, prepared.get("id"), False, is_tool=False)
            return prepared
        return super().handle(message)


def _configure_stdio_utf8() -> None:
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")


def run_stdio_server() -> None:
    _configure_stdio_utf8()
    logging.basicConfig(stream=sys.stderr, level=logging.WARNING)
    server = MCPServer()
    for raw_line in sys.stdin:
        if not raw_line.strip():
            continue
        try:
            message = json.loads(raw_line)
            response = (
                server.handle(message)
                if isinstance(message, dict)
                else _rpc_error(None, -32600, "JSON-RPC message must be an object")
            )
        except json.JSONDecodeError:
            response = _rpc_error(None, -32700, "parse error")
        except Exception:
            logger.exception("Finance MCP protocol handling failed")
            response = _rpc_error(None, -32603, "internal error")
        if response is not None:
            sys.stdout.write(json.dumps(response, ensure_ascii=False, separators=(",", ":")) + "\n")
            sys.stdout.flush()
