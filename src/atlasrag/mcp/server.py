"""Stateless Streamable HTTP endpoint for the authorized local evidence tool."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager, AsyncExitStack, nullcontext
from typing import Protocol
from uuid import uuid4

from pydantic import ValidationError

from atlasrag.domain.errors import (
    DependencyError,
    RuntimeNotReadyError,
    RuntimeShuttingDownError,
)
from atlasrag.domain.mcp import (
    McpCacheStatus,
    McpReasonCode,
    McpResponseStatus,
    McpTraceCorrelation,
    PrincipalContext,
    SearchDomainDocsRequest,
    SearchDomainDocsResponse,
)
from atlasrag.mcp.auth import (
    ASGIApp,
    JwtPrincipalResolver,
    McpAuthMiddleware,
    PrincipalResolver,
    Receive,
    Scope,
    Send,
    _unique_members,
    get_current_principal,
)
from atlasrag.mcp.config import McpConfig


class SearchService(Protocol):
    async def search_domain_docs(
        self,
        *,
        principal: PrincipalContext,
        request: SearchDomainDocsRequest,
        publication: AsyncExitStack | None = None,
    ) -> SearchDomainDocsResponse: ...


Lease = Callable[[], AbstractAsyncContextManager[bool]]
_TOOL = "search_domain_docs"


def _invalid_constant(value: str) -> None:
    raise ValueError("invalid JSON number")


def _json(value: object) -> bytes:
    return json.dumps(
        value, ensure_ascii=True, allow_nan=False, separators=(",", ":")
    ).encode("ascii")


def _error(code: int, message: str, ident: object = None) -> dict[str, object]:
    return {"jsonrpc": "2.0", "id": ident, "error": {"code": code, "message": message}}


class McpStreamableHttpApp:
    def __init__(
        self, config: McpConfig, service: SearchService, *, lease: Lease | None = None
    ) -> None:
        self._config = config
        self._service = service
        self._lease = lease

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            while True:
                event = await receive()
                if event["type"] == "lifespan.startup":
                    await send({"type": "lifespan.startup.complete"})
                elif event["type"] == "lifespan.shutdown":
                    await send({"type": "lifespan.shutdown.complete"})
                    return
        if scope["type"] != "http":
            return
        if scope["path"] == "/healthz" and scope["method"] == "GET":
            await self._send(
                send,
                200,
                {"status": "ok", "service": "atlas-rag-mcp", "adr003_local_only": True},
            )
            return
        if scope["path"] != self._config.mount_path:
            await self._send(send, 404, {"error": "Not found"})
            return
        if scope["method"] != "POST":
            await self._send(send, 405, {"error": "POST required"})
            return
        headers: dict[bytes, list[str]] = {}
        for k, v in scope["headers"]:
            headers.setdefault(k.lower(), []).append(v.decode("latin1").lower())
        types = headers.get(b"content-type", [])
        if (
            len(types) != 1
            or types[0].split(";")[0].strip() != "application/json"
            or headers.get(b"content-encoding", ["identity"]) != ["identity"]
        ):
            await self._send(
                send, 415, {"error": "Expected uncompressed application/json"}
            )
            return
        origins = headers.get(b"origin")
        hosts = headers.get(b"host", [])
        if len(hosts) != 1 or (
            origins is not None
            and origins != [f"{scope.get('scheme', 'http')}://{hosts[0]}"]
        ):
            await self._send(send, 403, {"error": "Invalid Origin"})
            return
        body = bytearray()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            chunk = message.get("body", b"")
            if len(body) + len(chunk) > self._config.max_request_bytes:
                await self._send(send, 413, {"error": "Payload too large"})
                return
            body.extend(chunk)
            if not message.get("more_body"):
                break
        try:
            rpc = json.loads(
                body.decode("utf-8"),
                object_pairs_hook=_unique_members,
                parse_constant=_invalid_constant,
            )
        except (ValueError, RecursionError):
            await self._send(send, 400, _error(-32700, "Parse error"))
            return
        if (
            not isinstance(rpc, dict)
            or rpc.get("jsonrpc") != "2.0"
            or not isinstance(rpc.get("method"), str)
            or not rpc["method"].strip()
        ):
            await self._send(send, 400, _error(-32600, "Invalid Request"))
            return
        method = rpc["method"]
        if "id" not in rpc and method.startswith("notifications/"):
            await self._send(send, 202, None)
            return
        ident = rpc.get("id")
        if type(ident) not in (str, int):
            await self._send(send, 400, _error(-32600, "Invalid request id"))
            return
        accepts = {
            entry.split(";")[0].strip()
            for line in headers.get(b"accept", [])
            for entry in line.split(",")
        }
        sse = accepts == {"text/event-stream"}
        params = rpc.get("params", {})
        if not isinstance(params, dict):
            response = _error(-32602, "Invalid params", ident)
        elif method == "initialize":
            response = {
                "jsonrpc": "2.0",
                "id": ident,
                "result": {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": "atlas-rag-mcp", "version": "1.0.0"},
                },
            }
        elif method == "tools/list":
            response = {
                "jsonrpc": "2.0",
                "id": ident,
                "result": {
                    "tools": [
                        {
                            "name": _TOOL,
                            "description": "Search authorized local documents",
                            "inputSchema": SearchDomainDocsRequest.model_json_schema(),
                        }
                    ]
                },
            }
        elif method == "tools/call" and params.get("name") == _TOOL:
            async with AsyncExitStack() as publication:
                result = await self._call(params.get("arguments"), publication)
                data = result.model_dump(mode="json")
                response = {
                    "jsonrpc": "2.0",
                    "id": ident,
                    "result": {
                        "structuredContent": data,
                        "content": [
                            {"type": "text", "text": _json(data).decode("ascii")}
                        ],
                        "isError": False,
                    },
                }
                # A slow transport cannot pin the PG authorization lock or runtime indefinitely.
                async with asyncio.timeout(5):
                    await self._send(send, 200, response, sse=sse)
            return
        elif method == "tools/call":
            response = _error(-32602, "Unknown tool", ident)
        else:
            response = _error(-32601, "Method not found", ident)
        await self._send(send, 200, response, sse=sse)

    async def _call(
        self, arguments: object, publication: AsyncExitStack
    ) -> SearchDomainDocsResponse:
        trace = f"mcp_trace_{uuid4().hex}"
        try:
            request = SearchDomainDocsRequest.model_validate(arguments)
        except ValidationError:
            if isinstance(arguments, dict) and isinstance(
                arguments.get("trace_correlation"), dict
            ):
                try:
                    correlation = McpTraceCorrelation.model_validate(
                        arguments["trace_correlation"]
                    )
                except ValidationError:
                    pass
                else:
                    trace = correlation.correlation_id or trace
            return SearchDomainDocsResponse(
                status=McpResponseStatus.DENIED,
                reason_code=McpReasonCode.INVALID_SCOPE_OR_VERSION,
                cache_status=McpCacheStatus.BYPASSED,
                trace_id=trace,
            )
        if request.trace_correlation and request.trace_correlation.correlation_id:
            trace = request.trace_correlation.correlation_id
        principal = get_current_principal()
        try:
            cache_trusted = await publication.enter_async_context(
                self._lease() if self._lease is not None else nullcontext(True)
            )
            if not cache_trusted:
                request = request.model_copy(update={"bypass_cache": True})
            return await self._service.search_domain_docs(
                principal=principal, request=request, publication=publication
            )
        except (RuntimeNotReadyError, RuntimeShuttingDownError, DependencyError):
            return SearchDomainDocsResponse(
                status=McpResponseStatus.DEGRADED,
                reason_code=McpReasonCode.RUNTIME_BLOCKED_OR_NOT_READY,
                cache_status=McpCacheStatus.BYPASSED,
                trace_id=trace,
            )

    async def _send(
        self, send: Send, status: int, payload: object, *, sse: bool = False
    ) -> None:
        body = b"" if payload is None else _json(payload)
        if sse:
            body = b"data: " + body + b"\n\n"
        if len(body) > self._config.max_response_bytes:
            ident = payload.get("id") if isinstance(payload, dict) else None
            body = _json(_error(-32603, "Response exceeds configured limit", ident))
            if len(body) + 8 > self._config.max_response_bytes:
                body = _json(_error(-32603, "Response exceeds configured limit"))
            if sse:
                body = b"data: " + body + b"\n\n"
            status = 500
        headers = [
            (b"content-type", b"text/event-stream" if sse else b"application/json"),
            (b"content-length", str(len(body)).encode()),
            (b"cache-control", b"no-store"),
            (b"x-content-type-options", b"nosniff"),
        ]
        if status == 405:
            headers.append((b"allow", b"POST"))
        await send(
            {"type": "http.response.start", "status": status, "headers": headers}
        )
        await send({"type": "http.response.body", "body": body})


def create_mcp_asgi_app(
    config: McpConfig,
    service: SearchService,
    *,
    lease: Lease | None = None,
    resolver: PrincipalResolver | None = None,
) -> ASGIApp:
    if not config.enabled:
        raise ValueError("MCP is disabled")
    return McpAuthMiddleware(
        McpStreamableHttpApp(config, service, lease=lease),
        resolver=resolver or JwtPrincipalResolver(config),
        mount_path=config.mount_path,
    )
