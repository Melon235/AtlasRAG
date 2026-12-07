"""Authenticated Streamable HTTP, the shared lease and Web transport isolation."""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from typing import Any, cast

import httpx
import pytest
from stage11.conftest import (
    build_test_dependencies,
    sample_runtime_config,
    start_test_coordinator,
)

from atlasrag.domain.errors import ConfigurationError
from atlasrag.mcp.auth import McpAuthenticationError, get_current_principal
from atlasrag.mcp.config import McpConfig, load_mcp_config
from atlasrag.mcp.server import create_mcp_asgi_app
from atlasrag.providers.index.schema import MILVUS_SCHEMA_VERSION_V2_ACL
from atlasrag.runtime.coordinator import ApplicationCoordinator, LocalEvidenceAccess
from atlasrag.runtime.tasks import TaskKind
from atlasrag.server.app import create_app
from atlasrag.server.config import ServerConfig
from stage13.test_m1_contracts_and_auth import _TEST_SECRET, _make_hs256_jwt
from stage13.test_m3_revalidation_and_service import DOC, REV, Harness


def config(**updates: object) -> McpConfig:
    env = {
        "ENABLED": "true",
        "AUTH_MODE": "HS256_SHARED_SECRET",
        "ISSUER": "atlas-control-plane",
        "AUDIENCE": "atlas-rag-mcp",
        "HS256_SECRET": _TEST_SECRET,
        "DOMAINS_CLAIM": "authorized_domains",
        "CLEARANCE_CLAIM": "clearance",
        "ROLES_CLAIM": "roles",
        "PRINCIPAL_ID_CLAIM": "principal_id",
        "MAX_TOKEN_TTL_SECONDS": "300",
        "CLOCK_SKEW_SECONDS": "0",
        "EVIDENCE_CACHE_ENABLED": "true",
    }
    cfg = load_mcp_config(environ={"ATLASRAG_MCP_" + k: v for k, v in env.items()})
    return McpConfig.model_validate(cfg.model_dump() | updates)


def auth(**updates: object) -> dict[str, str]:
    now = int(time.time())
    claims = {
        "iss": "atlas-control-plane",
        "aud": "atlas-rag-mcp",
        "sub": "control-service",
        "principal_id": "alice",
        "iat": now,
        "exp": now + 300,
        "authorized_domains": ["finance"],
        "roles": [],
        "clearance": "INTERNAL",
    } | updates
    return {"Authorization": "Bearer " + _make_hs256_jwt(claims)}


def rpc(method: str, params: object = None) -> dict[str, object]:
    return {
        "id": 7,
        "jsonrpc": "2.0",
        "method": method,
        "params": {} if params is None else params,
    }


def call(**updates: object) -> dict[str, object]:
    return rpc(
        "tools/call",
        {
            "name": "search_domain_docs",
            "arguments": {
                "query": "policy",
                "trace_correlation": {"correlation_id": "test-007"},
            }
            | updates,
        },
    )


@pytest.mark.asyncio
async def test_handshake_identity_and_content_negotiation() -> None:
    h = Harness()
    h.row = h.row.model_copy(update={"acl_principals": ("alice",)})
    app = create_mcp_asgi_app(config(), h.service)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://localhost",
        headers=auth(),
    ) as c:
        health = await c.get("/healthz")
        assert health.json() == {
            "status": "ok",
            "service": "atlas-rag-mcp",
            "adr003_local_only": True,
        }
        assert (await c.get("/mcp")).status_code == 405
        init = (await c.post("/mcp", json=rpc("initialize"))).json()["result"]
        assert init == {
            "protocolVersion": "2025-03-26",
            "serverInfo": {"name": "atlas-rag-mcp", "version": "1.0.0"},
            "capabilities": {"tools": {"listChanged": False}},
        }
        assert (
            await c.post(
                "/mcp", json={"jsonrpc": "2.0", "method": "notifications/initialized"}
            )
        ).status_code == 202
        tools = (await c.post("/mcp", json=rpc("tools/list"))).json()["result"]["tools"]
        assert [t["name"] for t in tools] == ["search_domain_docs"] and tools[0][
            "inputSchema"
        ]["additionalProperties"] is False
        for accept in ("application/json", "text/event-stream"):
            r = await c.post("/mcp", json=call(), headers={"Accept": accept})
            assert (
                r.headers["content-type"] == accept
                and r.headers["cache-control"] == "no-store"
                and r.headers["x-content-type-options"] == "nosniff"
            )
            frame = (
                json.loads(r.text.removeprefix("data: "))
                if accept == "text/event-stream"
                else r.json()
            )
            value = frame["result"]["structuredContent"]
            assert (
                frame["result"]["isError"] is False
                and json.loads(frame["result"]["content"][0]["text"]) == value
            )
            assert (
                value["trace_id"] == "test-007"
                and value["web_invoked"] is False
                and value["status"] == "OK"
            )
            assert [i["citation_id"] for i in value["evidence_items"]] == [
                "L1",
                "L2",
                "L3",
                "L4",
                "L5",
            ]
        cases: list[tuple[dict[str, object], str]] = [
            ({"requested_domains": []}, "AUTHORIZATION_DENIED"),
            ({"principal_id": "alice"}, "INVALID_SCOPE_OR_VERSION"),
            (
                {"document_version_constraints": {"revision_id": "invalid"}},
                "INVALID_SCOPE_OR_VERSION",
            ),
        ]
        for args, reason in cases:
            result = (await c.post("/mcp", json=call(**args))).json()["result"][
                "structuredContent"
            ]
            assert (
                result["status"] == "DENIED"
                and result["reason_code"] == reason
                and not result["evidence_items"]
            )
    with pytest.raises(McpAuthenticationError):
        get_current_principal()


@pytest.mark.asyncio
async def test_transport_bounds_and_invalid_credentials() -> None:
    h = Harness()
    app = create_mcp_asgi_app(
        config(max_request_bytes=1024, max_response_bytes=1024), h.service
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://localhost"
    ) as c:
        for headers in [
            {},
            {"Authorization": "Bearer bad"},
            auth(exp=int(time.time()) - 5),
            auth(aud="other"),
            auth(principal_id=None),
            auth(exp=int(time.time()) + 600),
        ]:
            r = await c.post("/mcp", json=rpc("tools/list"), headers=headers)
            assert (
                r.status_code == 401
                and r.headers["www-authenticate"] == "Bearer"
                and r.json()["reason_code"] == "UNAUTHENTICATED"
            )
        duplicate = list(auth().items()) * 2
        assert (
            await c.post("/mcp", json=rpc("initialize"), headers=duplicate)
        ).status_code == 401
        headers = {**auth(), "content-type": "application/json"}
        assert (
            await c.post("/mcp", content=b"x" * 1025, headers=headers)
        ).status_code == 413
        for hdr in [{"content-type": "text/plain"}, {"content-encoding": "gzip"}]:
            assert (
                await c.post("/mcp", content=b"{}", headers=headers | hdr)
            ).status_code == 415
        r = await c.post(
            "/mcp",
            content=b'{"jsonrpc":"2.0","id":1,"method":"tools/list","params":{"x":1,"x":2}}',
            headers=headers,
        )
        assert r.json()["error"]["code"] == -32700
        assert (
            await c.post(
                "/mcp",
                json=rpc(
                    "tools/call", {"name": "search_external_evidence", "arguments": {}}
                ),
                headers=headers,
            )
        ).json()["error"]["code"] == -32602
        r = await c.post("/mcp", json=rpc("tools/list"), headers=headers)
        assert r.status_code == 500 and len(r.content) <= 1024
        assert not h.embedding.queries


def test_missing_config_and_weak_secret_fail_closed() -> None:
    for secret in (" " * 40, "change-me-" * 5, "x" * 64):
        with pytest.raises(ValueError):
            config(hs256_secret=secret)
    with pytest.raises(ConfigurationError):
        load_mcp_config(environ={"ATLASRAG_MCP_ENABLED": "true"})


@pytest.mark.asyncio
async def test_shared_mount_lease_drains_and_web_remains_protected() -> None:
    h = Harness()
    coord, state = await start_test_coordinator()
    entered = asyncio.Event()
    release = asyncio.Event()

    async def pause(q: str, texts: tuple[str, ...]) -> tuple[float, ...]:
        entered.set()
        await release.wait()
        return await h.scores(q, texts)

    h.rank.side_effect = pause
    cfg = config()
    app = create_app(
        runtime_config=sample_runtime_config(),
        server_config=ServerConfig(),
        coordinator=coord,
        mcp_config=cfg,
        mcp_service=h.service,
    )
    try:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://127.0.0.1:8000",
                headers=auth(roles=["analyst"]),
            ) as c,
        ):
            assert (await c.post("/api/v1/sessions", json={})).status_code == 403
            assert (
                await c.post("/mcp", json=call(), headers={"Host": "unknown.invalid"})
            ).status_code == 403
            await coord.gate.set_admission_ready(False)

            async def blocked() -> None:
                res = (await c.post("/mcp", json=call())).json()["result"][
                    "structuredContent"
                ]
                assert (res["status"], res["reason_code"], res["evidence_items"]) == (
                    "DEGRADED",
                    "RUNTIME_BLOCKED_OR_NOT_READY",
                    [],
                )

            await blocked()
            await coord.gate.set_admission_ready(True)
            task = asyncio.create_task(c.post("/mcp", json=call()))
            await asyncio.wait_for(entered.wait(), 2)
            assert task in state.tasks.snapshot(TaskKind.QUERY)
            stopping = asyncio.create_task(coord.shutdown())
            await asyncio.sleep(0)
            assert not stopping.done()
            await blocked()
            release.set()
            assert (await task).json()["result"]["structuredContent"]["status"] == "OK"
            await stopping
            assert not state.tasks.snapshot()
    finally:
        release.set()
        await coord.shutdown()


@pytest.mark.asyncio
async def test_shared_factory_binds_owner_resources_and_blocks_during_recovery(
    tmp_path: Path,
) -> None:
    harness = Harness()
    deps, _ = build_test_dependencies()
    deps.local_evidence = LocalEvidenceAccess(
        harness.local, cast(Any, harness.uow), cast(Any, None)
    )
    owner = await ApplicationCoordinator.start(deps)
    runtime = sample_runtime_config()
    runtime = runtime.model_copy(
        update={
            "part_i": runtime.part_i.model_copy(
                update={"milvus_schema_version": MILVUS_SCHEMA_VERSION_V2_ACL}
            )
        }
    )
    manifest = tmp_path / "versions.json"
    manifest.write_text(
        json.dumps(
            {
                "documents": [
                    {
                        "document_id": DOC,
                        "revision_id": REV,
                        "document_version": "release-2",
                    }
                ]
            }
        )
    )
    cfg = config(publication_manifest_path=str(manifest), evidence_cache_enabled=False)
    try:
        app = create_app(
            runtime_config=runtime,
            server_config=ServerConfig(),
            coordinator=owner,
            mcp_config=cfg,
        )
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://127.0.0.1:8000",
                headers=auth(roles=["analyst"]),
            ) as c,
        ):
            response = (await c.post("/mcp", json=call())).json()["result"][
                "structuredContent"
            ]
            assert response["evidence_items"][0]["document_version"] == "release-2"
            await owner.gate.mark_blocked()
            recovery = await owner.gate.begin_recovery()
            await owner.gate.enter_exclusive_maintenance(recovery)
            blocked = (await c.post("/mcp", json=call())).json()["result"][
                "structuredContent"
            ]
            assert (
                blocked["reason_code"] == "RUNTIME_BLOCKED_OR_NOT_READY"
                and not blocked["evidence_items"]
            )
            await owner.gate.complete_maintenance(recovery, safe=True)
    finally:
        await owner.shutdown()
