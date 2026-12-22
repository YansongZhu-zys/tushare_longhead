from __future__ import annotations

import json
import time
from typing import Any
from urllib.parse import parse_qs, urljoin, urlsplit

import httpx

from ..config import mcp_effective_url, mcp_public_url, redact_text


class MCPError(RuntimeError):
    pass


def _parse_sse_events(text: str) -> list[tuple[str, str]]:
    """Return (event_name, data) tuples from a text/event-stream payload."""
    events: list[tuple[str, str]] = []
    event_name = "message"
    data_lines: list[str] = []
    for raw_line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = raw_line
        if line == "":
            if data_lines:
                events.append((event_name, "\n".join(data_lines)))
            event_name, data_lines = "message", []
            continue
        if line.startswith(":"):
            continue
        if line.startswith("event:"):
            event_name = line[6:].strip() or "message"
        elif line.startswith("data:"):
            data_lines.append(line[5:].lstrip())
    if data_lines:
        events.append((event_name, "\n".join(data_lines)))
    return events


def _extract_jsonrpc(text: str, content_type: str, request_id: Any = None) -> dict | None:
    if not text.strip():
        return None
    messages: list[dict] = []
    if "text/event-stream" in content_type or text.lstrip().startswith(("event:", "data:")):
        for _name, data in _parse_sse_events(text):
            try:
                obj = json.loads(data)
            except Exception:
                continue
            if isinstance(obj, list):
                messages.extend(m for m in obj if isinstance(m, dict))
            elif isinstance(obj, dict):
                messages.append(obj)
    else:
        try:
            obj = json.loads(text)
        except Exception:
            return None
        if isinstance(obj, list):
            messages.extend(m for m in obj if isinstance(m, dict))
        elif isinstance(obj, dict):
            messages.append(obj)
    if request_id is not None:
        for msg in messages:
            if msg.get("id") == request_id:
                return msg
        return messages[-1] if messages else None
    return messages[0] if messages else None


class MCPClient:
    """Generic MCP connector supporting Streamable HTTP and legacy SSE transports.

    Methods: initialize(), list_tools(), call_tool(name, arguments).
    The URL may carry a token query parameter; it is never logged or returned by status helpers.
    """

    PROTOCOL_VERSION = "2025-03-26"

    def __init__(self, url: str, timeout_s: float = 20.0, transport: str = "auto") -> None:
        self._url = url
        self._timeout = timeout_s
        path = urlsplit(url).path.lower()
        self.transport = "sse" if (transport == "sse" or (transport == "auto" and path.endswith("/sse"))) else "streamable_http"
        self.session_id: str = ""
        self.server_info: dict = {}
        self.protocol_version: str = ""
        self.instructions: str = ""
        self.last_latency_ms: int = 0
        self._initialized = False
        self._client = httpx.Client(timeout=timeout_s, follow_redirects=True)
        self._id = 0

    def close(self) -> None:
        try:
            self._client.close()
        except Exception:
            pass

    def __enter__(self) -> "MCPClient":
        return self

    def __exit__(self, *args) -> None:
        self.close()

    @property
    def public_url(self) -> str:
        return mcp_public_url() if self._url == mcp_effective_url() else redact_text(self._url.split("?")[0])

    @property
    def token_mask(self) -> str:
        try:
            q = parse_qs(urlsplit(self._url).query)
            token = (q.get("token") or q.get("api_key") or [""])[0]
        except Exception:
            token = ""
        if not token:
            return ""
        return "•" * 8 + token[-4:] if len(token) > 4 else "••••"

    def _next_id(self) -> int:
        self._id += 1
        return self._id

    def _headers(self) -> dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "User-Agent": "ashare-agent-mcp-client/1.0",
        }
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id
            headers["mcp-session-id"] = self.session_id
        return headers

    def _rpc(self, method: str, params: dict | None = None, notify: bool = False) -> dict | None:
        payload: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if not notify:
            payload["id"] = self._next_id()
        if params is not None:
            payload["params"] = params
        started = time.perf_counter()
        try:
            if self.transport == "sse":
                msg = self._rpc_via_sse(payload, notify)
            else:
                msg = self._rpc_streamable(payload, notify)
        finally:
            self.last_latency_ms = int((time.perf_counter() - started) * 1000)
        return msg

    def _rpc_streamable(self, payload: dict, notify: bool) -> dict | None:
        try:
            resp = self._client.post(self._url, json=payload, headers=self._headers())
        except Exception as exc:
            raise MCPError(redact_text(f"网络错误: {type(exc).__name__}: {exc}")) from exc
        sid = resp.headers.get("Mcp-Session-Id") or resp.headers.get("mcp-session-id")
        if sid:
            self.session_id = sid
        if resp.status_code >= 400:
            raise MCPError(f"HTTP {resp.status_code}: {redact_text(resp.text[:300])}")
        if notify:
            return None
        msg = _extract_jsonrpc(resp.text, resp.headers.get("content-type", ""), payload.get("id"))
        if msg is None:
            raise MCPError("MCP 返回为空或无法解析")
        if "error" in msg:
            raise MCPError(redact_text(f"MCP error: {msg['error']}")[:300])
        return msg

    def _rpc_via_sse(self, payload: dict, notify: bool) -> dict | None:
        """Legacy HTTP+SSE transport: GET event-stream, discover POST endpoint, send JSON-RPC, await response."""
        headers = {"Accept": "text/event-stream", "User-Agent": "ashare-agent-mcp-client/1.0"}
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id
        try:
            with self._client.stream("GET", self._url, headers=headers, timeout=self._timeout) as stream:
                if stream.status_code >= 400:
                    raise MCPError(f"SSE HTTP {stream.status_code}")
                sid = stream.headers.get("Mcp-Session-Id") or stream.headers.get("mcp-session-id")
                if sid:
                    self.session_id = sid
                endpoint = ""
                event_name = "message"
                data_lines: list[str] = []
                posted = False
                for line in stream.iter_lines():
                    if line == "":
                        if data_lines:
                            data = "\n".join(data_lines)
                            if event_name == "endpoint":
                                endpoint = urljoin(self._url, data.strip())
                            elif not posted and endpoint:
                                post_headers = self._headers()
                                post_resp = self._client.post(endpoint, json=payload, headers=post_headers)
                                sid2 = post_resp.headers.get("Mcp-Session-Id") or post_resp.headers.get("mcp-session-id")
                                if sid2:
                                    self.session_id = sid2
                                if post_resp.status_code >= 400:
                                    raise MCPError(f"SSE POST HTTP {post_resp.status_code}")
                                posted = True
                                if notify:
                                    return None
                            else:
                                try:
                                    obj = json.loads(data)
                                except Exception:
                                    obj = None
                                if isinstance(obj, dict) and obj.get("id") == payload.get("id"):
                                    if "error" in obj:
                                        raise MCPError(redact_text(f"MCP error: {obj['error']}"))
                                    return obj
                        event_name, data_lines = "message", []
                        continue
                    if line.startswith("event:"):
                        event_name = line[6:].strip() or "message"
                    elif line.startswith("data:"):
                        data_lines.append(line[5:].lstrip())
                    elif line.startswith(":"):
                        continue
                if not posted and endpoint:
                    self._client.post(endpoint, json=payload, headers=self._headers())
                    if notify:
                        return None
                raise MCPError("SSE 连接结束但未收到响应")
        except MCPError:
            raise
        except Exception as exc:
            raise MCPError(redact_text(f"SSE 网络错误: {type(exc).__name__}: {exc}")) from exc

    def initialize(self) -> dict:
        msg = self._rpc(
            "initialize",
            {
                "protocolVersion": self.PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "ashare-agent", "version": "1.0.0"},
            },
        )
        result = (msg or {}).get("result") or {}
        self.protocol_version = str(result.get("protocolVersion") or self.PROTOCOL_VERSION)
        self.server_info = result.get("serverInfo") or {}
        self.instructions = str(result.get("instructions") or "")
        try:
            self._rpc("notifications/initialized", {}, notify=True)
        except MCPError:
            # Some servers accept initialized as a normal notification; failing it should not hide a valid initialize.
            pass
        self._initialized = True
        return result

    def list_tools(self) -> list[dict]:
        if not self._initialized:
            self.initialize()
        msg = self._rpc("tools/list", {}) or {}
        return ((msg.get("result") or {}).get("tools")) or []

    def call_tool(self, name: str, arguments: dict | None = None) -> Any:
        if not self._initialized:
            self.initialize()
        msg = self._rpc("tools/call", {"name": name, "arguments": arguments or {}}) or {}
        result = msg.get("result") or {}
        content = result.get("content") or []
        texts: list[str] = []
        for item in content:
            if isinstance(item, dict):
                if item.get("type") == "text":
                    texts.append(str(item.get("text", "")))
                elif "text" in item:
                    texts.append(str(item["text"]))
        if result.get("isError"):
            raise MCPError(redact_text("工具执行失败: " + (" ".join(texts) or str(result))[:300]))
        if result.get("structuredContent") is not None:
            return result["structuredContent"]
        for text in texts:
            stripped = text.strip()
            if not stripped:
                continue
            try:
                return json.loads(stripped)
            except Exception:
                continue
        return {"text": "\n".join(texts)}
