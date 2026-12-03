"""Offline tests for Stage 12 static Web Demo routes, headers, security, and wheel packaging."""

from __future__ import annotations

import os
import re
import shutil
import site
import subprocess
import sys
import tomllib
import zipfile
from importlib.resources import files as resource_files
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from stage11.conftest import sample_runtime_config, start_test_coordinator

from atlasrag.domain.requests import UserTurnRequest
from atlasrag.domain.results import FinalResponse
from atlasrag.server.app import create_app
from atlasrag.server.config import ServerConfig

REPO_ROOT = Path(__file__).resolve().parents[2]
WEB_DIR = REPO_ROOT / "src" / "atlasrag" / "server" / "web"


def _find_uv() -> str | None:
    found = shutil.which("uv")
    if found is not None:
        return found
    candidate = Path.home() / ".local" / "bin" / "uv"
    return str(candidate) if candidate.is_file() else None


def test_static_routes_headers_and_security_exclusions(tmp_path: Path) -> None:
    kb_dir = tmp_path / "kb"
    kb_dir.mkdir()
    secret_doc = kb_dir / "secret_manual.md"
    secret_doc.write_text("# Private KB\nInternal secret text.\n", encoding="utf-8")

    runtime_cfg = sample_runtime_config()
    runtime_cfg = runtime_cfg.model_copy(
        update={
            "infrastructure": runtime_cfg.infrastructure.model_copy(
                update={"knowledge_directory": str(kb_dir)}
            )
        }
    )
    server_cfg = ServerConfig(port=8124)

    async def _retrieval(req: UserTurnRequest) -> FinalResponse:
        del req
        return FinalResponse(answer_text="ok", citations=())

    async def _coord_factory(_cfg: Any) -> Any:
        coord, _ = await start_test_coordinator(retrieval=_retrieval)
        return coord

    app = create_app(
        runtime_config=runtime_cfg,
        server_config=server_cfg,
        coordinator_factory=_coord_factory,
    )
    with TestClient(app, base_url="http://127.0.0.1:8124") as client:
        index_res = client.get("/")
        assert index_res.status_code == 200
        assert index_res.headers["content-type"].startswith("text/html")
        assert index_res.headers["cache-control"] == "no-store"
        assert index_res.headers["x-content-type-options"] == "nosniff"
        assert index_res.headers["referrer-policy"] == "no-referrer"
        csp = index_res.headers["content-security-policy"]
        assert "default-src 'none'" in csp
        assert "script-src 'self'" in csp
        assert "style-src 'self'" in csp
        assert "connect-src 'self'" in csp
        assert "unsafe-inline" not in csp
        assert "unsafe-eval" not in csp
        assert "AtlasRAG Web Demo" in index_res.text

        css_res = client.get("/static/app.css")
        assert css_res.status_code == 200
        assert css_res.headers["content-type"].startswith("text/css")
        assert css_res.headers["cache-control"] == "no-store"
        assert css_res.headers["x-content-type-options"] == "nosniff"

        js_res = client.get("/static/app.js")
        assert js_res.status_code == 200
        assert js_res.headers["content-type"].startswith("application/javascript")
        assert js_res.headers["cache-control"] == "no-store"
        assert js_res.headers["x-content-type-options"] == "nosniff"

        # Host validation enforced on static routes (DNS rebinding guard).
        bad_host = client.get("/", headers={"Host": "evil.example:8124"})
        assert bad_host.status_code == 403
        assert bad_host.json()["error_code"] == "FORBIDDEN"

        bad_static_host = client.get(
            "/static/app.js", headers={"Host": "evil.example:8124"}
        )
        assert bad_static_host.status_code == 403

        # Cross-origin browser request rejected on state-changing routes.
        cross_origin = client.post(
            "/api/v1/sessions",
            headers={
                "Origin": "http://evil.example:8124",
                "X-AtlasRAG-Client": "web",
            },
            json={"client_kind": "web"},
        )
        assert cross_origin.status_code == 403

        # Unknown routes, path traversal, and knowledge_directory files are never exposed.
        for forbidden_path in (
            "/static/unknown.js",
            "/static/../app.py",
            "/static/%2e%2e/app.py",
            "/secret_manual.md",
            "/static/secret_manual.md",
            "/control.token",
            "/server.json",
        ):
            res = client.get(forbidden_path)
            assert res.status_code == 404, forbidden_path
            assert res.json()["error_code"] == "INVALID_REQUEST"
            assert "Internal secret text" not in res.text


def test_static_assets_exclude_unsafe_sinks_and_control_plane() -> None:
    index_html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
    app_js = (WEB_DIR / "app.js").read_text(encoding="utf-8")

    # Zero inline scripts, inline styles, or inline event attributes.
    assert "<style" not in index_html.lower()
    assert re.search(r"<script(?![^>]*\bsrc=)", index_html, re.IGNORECASE) is None
    assert re.search(r"\bon[a-z]+\s*=", index_html, re.IGNORECASE) is None

    app_js_code = re.sub(r"/\*.*?\*/", "", app_js, flags=re.DOTALL)
    app_js_code = re.sub(r"//[^\n]*", "", app_js_code)

    # Zero unsafe DOM sinks, browser storage leakage, or control-plane references in app.js.
    for forbidden in (
        "innerHTML",
        "outerHTML",
        "insertAdjacentHTML",
        "document.write",
        "eval(",
        "new Function",
        "sessionStorage",
        "localStorage",
        "document.cookie",
        "control.token",
        "/api/v1/control",
        "file://",
    ):
        assert forbidden not in app_js_code, (
            f"forbidden token found in app.js: {forbidden}"
        )

    # Verify package resource resolution works directly via importlib.resources.
    pkg_root = resource_files("atlasrag.server.web")
    for name in ("index.html", "app.css", "app.js"):
        assert pkg_root.joinpath(name).read_bytes() == (WEB_DIR / name).read_bytes()


def test_built_wheel_includes_web_assets_and_serves_outside_source_checkout(
    tmp_path: Path,
) -> None:
    pyproject = tomllib.loads(
        (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    )
    package_data = pyproject["tool"]["setuptools"]["package-data"]
    assert package_data["atlasrag.server.web"] == ["index.html", "app.css", "app.js"]

    uv_bin = _find_uv()
    if uv_bin is None:
        pytest.skip("uv binary unavailable for wheel build verification")

    pkg_src = tmp_path / "pkg_src"
    pkg_src.mkdir()
    shutil.copy2(REPO_ROOT / "pyproject.toml", pkg_src / "pyproject.toml")
    shutil.copy2(REPO_ROOT / "LICENSE", pkg_src / "LICENSE")
    shutil.copy2(REPO_ROOT / "README.md", pkg_src / "README.md")
    shutil.copytree(REPO_ROOT / "src", pkg_src / "src")

    wheel_dir = tmp_path / "dist"
    wheel_dir.mkdir()
    build = subprocess.run(
        [uv_bin, "build", "--wheel", "--offline", "--out-dir", str(wheel_dir)],
        cwd=str(pkg_src),
        capture_output=True,
        text=True,
        check=False,
    )
    if build.returncode != 0 and "No solution found" in build.stderr:
        build = subprocess.run(
            [uv_bin, "build", "--wheel", "--out-dir", str(wheel_dir)],
            cwd=str(pkg_src),
            capture_output=True,
            text=True,
            check=False,
        )
    assert build.returncode == 0, build.stderr

    wheels = list(wheel_dir.glob("atlasrag-*.whl"))
    assert len(wheels) == 1
    wheel_path = wheels[0]

    with zipfile.ZipFile(wheel_path) as zf:
        names = set(zf.namelist())
        for expected in (
            "atlasrag/server/web/__init__.py",
            "atlasrag/server/web/index.html",
            "atlasrag/server/web/app.css",
            "atlasrag/server/web/app.js",
        ):
            assert expected in names

    # Extract wheel to an isolated directory outside repo checkout and import/serve from there.
    installed_site = tmp_path / "site"
    installed_site.mkdir()
    with zipfile.ZipFile(wheel_path) as zf:
        zf.extractall(installed_site)

    outside_cwd = tmp_path / "outside"
    outside_cwd.mkdir()

    probe_script = f"""
import importlib.resources
from pathlib import Path
from typing import Any
import atlasrag.server.web as web_pkg
from fastapi.testclient import TestClient
from atlasrag.config.models import RuntimeConfig
from atlasrag.server.app import create_app
from atlasrag.server.config import ServerConfig

site_root = Path({str(installed_site)!r}).resolve()
pkg_file = Path(web_pkg.__file__).resolve()
assert site_root in pkg_file.parents, f"Expected wheel site import, got {{pkg_file}}"

cfg = RuntimeConfig.model_validate({{
    "infrastructure": {{
        "knowledge_directory": str(Path({str(outside_cwd)!r})),
        "postgres_host": "127.0.0.1",
        "postgres_port": 5432,
        "postgres_database": "atlasrag",
        "postgres_user": "atlasrag",
        "postgres_password": "secret",
        "redis_host": "127.0.0.1",
        "redis_port": 6379,
        "milvus_host": "127.0.0.1",
        "milvus_port": 19530,
        "searxng_url": "http://127.0.0.1:8080",
    }},
    "models": {{
        "embedding_model_id": "Qwen/Qwen3-Embedding-0.6B",
        "embedding_model_revision": "97b0c614be4d77ee51c0cef4e5f07c00f9eb65b3",
        "embedding_tokenizer_id": "Qwen/Qwen3-Embedding-0.6B",
        "embedding_tokenizer_revision": "97b0c614be4d77ee51c0cef4e5f07c00f9eb65b3",
        "reranker_model_id": "BAAI/bge-reranker-v2-m3",
        "reranker_model_revision": "953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e",
        "query_model_id": "deepseek-chat",
        "query_model_revision": "deepseek-chat",
        "generation_model_id": "deepseek-chat",
        "generation_model_revision": "deepseek-chat",
        "deepseek_api_key": "secret",
        "model_device": "cuda",
    }},
    "part_i": {{
        "loader_behavior_version": "loader-v1",
        "parser_behavior_version": "parser-v1",
        "chunker_behavior_version": "chunker-v1",
        "representation_version": "representation-v1",
        "embedding_dimension": 1024,
        "bm25_analyzer": "standard",
        "milvus_schema_version": "schema-v1",
        "milvus_index_version": "index-v1",
    }},
    "retrieval": {{
        "query_construction_version": "query-construction-v1",
        "retrieval_semantics_version": "retrieval-v1",
        "sufficiency_strategy": "evidence-coverage",
        "sufficiency_version": "sufficiency-v1",
        "reranker_strategy": "cross-encoder",
    }},
    "answer": {{
        "generation_prompt_version": "generation-v1",
        "web_evidence_strategy": "sanitized-content",
        "compression_strategy": "lossless-v1",
        "citation_policy_version": "citation-v1",
        "output_policy_version": "output-v1",
    }},
    "cache": {{
        "query_cache_enabled": True,
        "parent_cache_enabled": True,
        "query_ttl_seconds": 600,
        "parent_ttl_seconds": 3600,
    }},
    "maintenance": {{
        "max_document_concurrency": 2,
        "drain_timeout_seconds": 30.0,
        "shutdown_timeout_seconds": 10.0,
    }},
    "observability": {{
        "trace_sample_rate": 0.25,
        "log_level": "INFO",
        "log_directory": str(Path({str(outside_cwd)!r})),
        "log_queries": False,
    }},
}})

class _StubGate:
    mode = "SERVING"
    lifecycle_generation = 1
    active_queries = 0

class _StubCoord:
    gate = _StubGate()
    async def shutdown(self) -> None:
        return None

async def _fake_coord(_cfg: Any = None) -> Any:
    return _StubCoord()

app = create_app(
    runtime_config=cfg,
    server_config=ServerConfig(port=8125),
    coordinator_factory=_fake_coord,
)
with TestClient(app, base_url="http://127.0.0.1:8125") as client:
    for path in ("/", "/static/app.css", "/static/app.js"):
        r = client.get(path)
        assert r.status_code == 200, (path, r.status_code)
"""
    dep_sites = os.pathsep.join([str(installed_site), *site.getsitepackages()])
    env = {
        "PATH": os.environ.get("PATH", ""),
        "PYTHONPATH": dep_sites,
    }
    proc = subprocess.run(
        [sys.executable, "-c", probe_script],
        cwd=str(outside_cwd),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr + proc.stdout


def test_javascript_client_unit_suite_passes_under_node() -> None:
    node_bin = shutil.which("node")
    if node_bin is None:
        pytest.skip("node executable not available")
    proc = subprocess.run(
        [node_bin, "--test", "tests/stage12/web_client.test.mjs"],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr + proc.stdout
