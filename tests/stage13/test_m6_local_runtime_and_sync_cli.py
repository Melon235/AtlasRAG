"""Real directory publications, inherited directory handles and loopback process."""

from __future__ import annotations

import hashlib
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
from stage11.conftest import sample_runtime_config

from atlasrag.domain.ingestion.source import derive_document_id, derive_revision_id
from atlasrag.mcp.directory_files import DIRECTORY_PIPELINE
from atlasrag.mcp.local_runtime import (
    LocalDirectoryMcpRuntime,
    create_local_directory_mcp_app,
)
from atlasrag.server.app import create_app
from atlasrag.server.config import ServerConfig
from scripts.check_import_boundaries import scan_file
from stage13.test_m5_mcp_http_and_runtime import auth, call, config


def publish(
    root: Path, *, version: str = "business-1", grants: list[str] | None = None
) -> Path:
    manifest = root / ".atlasrag-mcp.json"
    manifest.write_text(
        json.dumps(
            {
                "documents": [
                    {
                        "path": "policy.md",
                        "domain_id": "finance",
                        "classification": "INTERNAL",
                        "acl_principals": ["alice"] if grants is None else grants,
                        "document_id": derive_document_id("policy.md"),
                        "document_version": version,
                    }
                ]
            }
        )
    )
    return manifest


def cli(*args: str, pass_fds: tuple[int, ...] = ()) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(Path(sys.executable).with_name("atlasrag")), *args],
        text=True,
        capture_output=True,
        pass_fds=pass_fds,
        timeout=10,
        check=False,
    )


@pytest.mark.asyncio
async def test_directory_http_refresh_and_revocation(tmp_path: Path) -> None:
    doc = tmp_path / "policy.md"
    doc.write_text("finance policy A")
    publish(tmp_path)
    app = create_local_directory_mcp_app(tmp_path, config())
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://localhost",
        headers=auth(),
    ) as c:

        async def search(**kwargs: Any) -> dict[str, Any]:
            r = await c.post("/mcp", json=call(**kwargs))
            assert r.status_code == 200
            data: dict[str, Any] = r.json()["result"]["structuredContent"]
            return data

        first = await search()
        assert first["status"] == "OK" and first["cache_status"] == "MISS"
        item = first["evidence_items"][0]
        digest = hashlib.sha256(doc.read_bytes()).hexdigest()
        assert (
            item["citation_id"] == "L1"
            and item["source_anchor"] is None
            and item["content_hash"] == digest
        )
        assert item["revision_id"] == derive_revision_id(
            derive_document_id(doc.name), digest, DIRECTORY_PIPELINE
        )
        assert (await search())["cache_status"] == "HIT"
        scopes: list[dict[str, object]] = [
            {"requested_domains": ["sales"]},
            {"requested_max_classification": "PUBLIC_INTERNAL"},
        ]
        for scope in scopes:
            result = await search(**scope)
            assert (
                result["status"] in {"EMPTY", "DENIED"} and not result["evidence_items"]
            )
        runtime = LocalDirectoryMcpRuntime(tmp_path, config())
        await runtime.refresh()
        initial = await runtime.get_epochs(["finance"])
        doc.write_text("changed finance policy B")
        publish(tmp_path, version="business-2")
        changed = await search()
        assert changed["cache_status"] == "MISS"
        new = changed["evidence_items"][0]
        assert (
            new["revision_id"] != item["revision_id"]
            and new["content"] == doc.read_text()
            and new["document_version"] == "business-2"
        )
        await runtime.refresh()
        assert (await runtime.get_epochs(["finance"]))["finance"] == initial[
            "finance"
        ] + 1
        added = tmp_path / "commission.md"
        added.write_text("commission schedule")
        manifest = tmp_path / ".atlasrag-mcp.json"
        records = json.loads(manifest.read_text())["documents"]
        records.append(
            records[0]
            | {
                "path": added.name,
                "document_id": derive_document_id(added.name),
                "document_version": "new-business-1",
            }
        )
        manifest.write_text(json.dumps({"documents": records}))
        receipt = cli(
            "sync",
            "--knowledge-dir",
            str(tmp_path),
            "--domain",
            "finance",
            "--trace-id",
            "sync_new_publication",
            "--json",
        )
        assert receipt.returncode == 0, receipt.stderr
        synced = json.loads(receipt.stdout)
        found = (await search(query="commission"))["evidence_items"][0]
        assert found["document_id"] == derive_document_id(added.name)
        assert found["revision_id"] == synced["revision_id"]
        assert found["content_hash"] == synced["content_hash"]
        publish(tmp_path, grants=[])
        assert (await search())["evidence_items"] == []
        (tmp_path / ".atlasrag-mcp.json").unlink()
        assert (await search(requested_domains=[]))["status"] == "DENIED"
        degraded = await search()
        assert degraded["status"] == "DEGRADED" and not degraded["evidence_items"]
        with pytest.raises(ValueError, match="enterprise"):
            create_app(
                runtime_config=sample_runtime_config(),
                server_config=ServerConfig(),
                mcp_config=config(),
                mcp_service=runtime.service,
            )


@pytest.mark.parametrize("fd_mode", [False, True])
def test_sync_receipt_for_real_directory(tmp_path: Path, fd_mode: bool) -> None:
    doc = tmp_path / "policy.md"
    doc.write_bytes(b"published policy\r\n")
    (tmp_path / ".marker").write_text("ignored")
    fd = os.open(tmp_path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        proc = cli(
            "sync",
            "--knowledge-dir",
            f"/proc/self/fd/{fd}" if fd_mode else str(tmp_path),
            "--domain",
            "sales",
            "--trace-id",
            "trace_cli_01",
            "--json",
            pass_fds=(fd,) if fd_mode else (),
        )
    finally:
        os.close(fd)
    assert proc.returncode == 0, proc.stderr
    assert len(proc.stdout.splitlines()) == 1 and len(proc.stdout.encode()) <= 65536
    sha = hashlib.sha256(doc.read_bytes()).hexdigest()
    assert json.loads(proc.stdout) == {
        "sync_id": "sync_trace_cli_01",
        "domain_id": "sales",
        "content_hash": sha,
        "revision_id": derive_revision_id(
            derive_document_id("policy.md"), sha, DIRECTORY_PIPELINE
        ),
        "synced_files": ["policy.md"],
    }


def test_empty_link_and_invalid_sync_arguments(tmp_path: Path) -> None:
    root = tmp_path / "docs"
    root.mkdir()

    def sync(domain: str = "finance") -> int:
        return cli(
            "sync",
            "--knowledge-dir",
            str(root),
            "--domain",
            domain,
            "--trace-id",
            "trace",
            "--json",
        ).returncode

    assert sync() != 0
    outside = tmp_path / "outside.md"
    outside.write_text("outside")
    (root / "linked.md").symlink_to(outside)
    assert sync() != 0
    (root / "linked.md").unlink()
    (root / "real.md").write_text("safe")
    assert sync("invalid domain") != 0
    assert cli("sync", "--knowledge-dir", str(root), "--json").returncode != 0


@pytest.mark.parametrize("module", ["server", "local_runtime", "directory_files"])
def test_m5_modules_enforce_local_boundary(tmp_path: Path, module: str) -> None:
    path = tmp_path / f"src/atlasrag/mcp/{module}.py"
    path.parent.mkdir(parents=True)
    path.write_text("from atlasrag.graphs import rag_core")
    assert any(
        "mcp module may not import" in d.message for d in scan_file(path, tmp_path)
    )


def test_mcp_serve_real_loopback(tmp_path: Path) -> None:
    cfg = config()
    env = {
        **os.environ,
        "ATLASRAG_MCP_CONFIG_JSON": json.dumps(
            cfg.model_dump(mode="json")
            | {
                "hs256_secret": cfg.hs256_secret.get_secret_value()
                if cfg.hs256_secret
                else ""
            }
        ),
    }
    (tmp_path / "policy.md").write_text("directory policy")
    publish(tmp_path)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    cmd = [
        str(Path(sys.executable).with_name("atlasrag")),
        "mcp-serve",
        "--knowledge-dir",
        str(tmp_path),
        "--port",
        str(port),
    ]
    started = time.monotonic()
    with subprocess.Popen(
        cmd, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True
    ) as process:
        try:
            until = started + 2.0
            with httpx.Client(
                base_url=f"http://127.0.0.1:{port}", trust_env=False, timeout=1
            ) as client:
                while time.monotonic() < until and process.poll() is None:
                    try:
                        if client.get("/healthz").status_code == 200:
                            break
                    except httpx.ConnectError:
                        time.sleep(0.03)
                else:
                    pytest.fail(
                        "MCP did not become reachable on loopback within 2 seconds"
                    )
                assert time.monotonic() <= until
                assert process.poll() is None
                result = client.post("/mcp", json=call(), headers=auth()).json()[
                    "result"
                ]["structuredContent"]
                assert result["evidence_items"][0]["content"] == "directory policy"
        finally:
            process.terminate()
            process.wait(timeout=5)
