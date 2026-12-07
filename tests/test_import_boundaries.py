"""Behavioral tests for the production import-boundary checker."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
CHECKER = REPOSITORY_ROOT / "scripts" / "check_import_boundaries.py"


def run_checker(root: Path) -> subprocess.CompletedProcess[str]:
    """Execute the real checker against a repository-shaped fixture tree."""
    return subprocess.run(
        [sys.executable, str(CHECKER), "--root", str(root)],
        cwd=REPOSITORY_ROOT,
        check=False,
        capture_output=True,
        text=True,
    )


def write_production_module(root: Path, source: str, name: str = "module.py") -> Path:
    """Write a module below the production package in a temporary tree."""
    module = root / "src" / "atlasrag" / "nested" / name
    module.parent.mkdir(parents=True, exist_ok=True)
    module.write_text(source, encoding="utf-8")
    return module


def write_layer_module(
    root: Path,
    layer: str,
    source: str,
    name: str = "module.py",
) -> Path:
    """Write a module inside one production architecture layer."""

    module = root / "src" / "atlasrag" / layer / "nested" / name
    module.parent.mkdir(parents=True, exist_ok=True)
    module.write_text(source, encoding="utf-8")
    return module


@pytest.mark.parametrize(
    "relative_path",
    [
        "domain/indexing/models.py",
        "services/indexing/representation.py",
    ],
)
@pytest.mark.parametrize(
    "module",
    [
        "atlasrag.providers",
        "atlasrag.repositories",
        "atlasrag.graphs",
        "torch",
        "transformers",
        "pymilvus",
        "httpx",
        "socket",
    ],
)
def test_stage4_pure_indexing_boundaries_reject_clients_and_orchestration(
    tmp_path: Path, relative_path: str, module: str
) -> None:
    path = tmp_path / "src" / "atlasrag" / relative_path
    path.parent.mkdir(parents=True)
    path.write_text(f"import {module}\n", encoding="utf-8")
    result = run_checker(tmp_path)
    assert result.returncode != 0
    assert f"may not import '{module}'" in result.stderr


def test_real_repository_respects_import_boundaries() -> None:
    result = run_checker(REPOSITORY_ROOT)

    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize(
    "relative_path",
    [
        "graphs/indexing/document_build.py",
        "graphs/indexing/contracts.py",
        "graphs/indexing/state.py",
        "graphs/indexing/unapproved.py",
    ],
)
@pytest.mark.parametrize(
    "imported",
    [
        "psycopg",
        "redis",
        "httpx",
        "pymilvus",
        "torch",
        "atlasrag.repositories.postgres.uow",
        "atlasrag.providers.parsing.text",
        "langgraph.checkpoint.memory",
    ],
)
def test_thin_build_graph_cannot_import_plumbing(
    tmp_path: Path,
    relative_path: str,
    imported: str,
) -> None:
    path = tmp_path / "src/atlasrag" / relative_path
    path.parent.mkdir(parents=True)
    path.write_text(f"import {imported}\n", encoding="utf-8")
    result = run_checker(tmp_path)
    assert result.returncode != 0


def test_langgraph_execution_is_allowed_only_in_exact_build_graph(
    tmp_path: Path,
) -> None:
    graph = tmp_path / "src/atlasrag/graphs/indexing/document_build.py"
    graph.parent.mkdir(parents=True)
    graph.write_text("from langgraph.graph import StateGraph\n", encoding="utf-8")
    assert run_checker(tmp_path).returncode == 0
    other = graph.with_name("other.py")
    other.write_text("from langgraph.graph import StateGraph\n", encoding="utf-8")
    assert run_checker(tmp_path).returncode != 0


def test_build_graph_rejects_sql_even_without_driver_import(tmp_path: Path) -> None:
    graph = tmp_path / "src/atlasrag/graphs/indexing/document_build.py"
    graph.parent.mkdir(parents=True)
    graph.write_text('query = "SELECT * FROM documents"\n', encoding="utf-8")
    assert run_checker(tmp_path).returncode != 0


@pytest.mark.parametrize(
    "source",
    [
        "from atlasrag.providers import cache\n",
        "from ...providers import cache\n",
        "from atlasrag.services import retrieval\n",
        "from ..retrieval import search\n",
        "from redis.asyncio import Redis\n",
    ],
)
def test_indexing_service_boundary_resolves_import_forms(
    tmp_path: Path, source: str
) -> None:
    path = tmp_path / "src/atlasrag/services/indexing/publication.py"
    path.parent.mkdir(parents=True)
    path.write_text(source, encoding="utf-8")
    result = run_checker(tmp_path)
    assert result.returncode != 0
    assert "indexing service may not import" in result.stderr


@pytest.mark.parametrize(
    "source",
    [
        "import docling\n",
        "import mineru\n",
        "from sqlalchemy import text\n",
        "from sqlite3 import connect\n",
    ],
)
def test_graph_nodes_cannot_import_parser_or_database_sdks(
    tmp_path: Path, source: str
) -> None:
    path = tmp_path / "src/atlasrag/graphs/indexing/document_build.py"
    path.parent.mkdir(parents=True)
    path.write_text(source, encoding="utf-8")
    assert run_checker(tmp_path).returncode != 0


@pytest.mark.parametrize(
    "source",
    [
        "from atlasrag.services.indexing.build import *\n",
        "from atlasrag.services.indexing.ports import *\n",
        "from langgraph.graph import *\n",
    ],
)
def test_exact_graph_capabilities_do_not_allow_wildcard_imports(
    tmp_path: Path, source: str
) -> None:
    path = tmp_path / "src/atlasrag/graphs/indexing/document_build.py"
    path.parent.mkdir(parents=True)
    path.write_text(source, encoding="utf-8")
    assert run_checker(tmp_path).returncode != 0


@pytest.mark.parametrize("sdk", ["torch", "transformers", "huggingface_hub"])
@pytest.mark.parametrize(
    "relative_path",
    [
        "providers/embedding/base.py",
        "providers/embedding/profile.py",
        "providers/embedding/unapproved.py",
        "services/indexing/unknown.py",
        "graphs/nodes/unknown.py",
    ],
)
def test_embedding_sdks_cannot_escape_exact_adapter(
    tmp_path: Path, sdk: str, relative_path: str
) -> None:
    path = tmp_path / "src/atlasrag" / relative_path
    path.parent.mkdir(parents=True)
    path.write_text(f"import {sdk}\n", encoding="utf-8")
    result = run_checker(tmp_path)
    assert result.returncode != 0
    assert "embedding SDK" in result.stderr


def test_embedding_adapter_allows_only_its_sdk_location(tmp_path: Path) -> None:
    path = tmp_path / "src/atlasrag/providers/embedding/qwen.py"
    path.parent.mkdir(parents=True)
    path.write_text(
        "import torch\nimport transformers\nimport huggingface_hub\n", encoding="utf-8"
    )
    result = run_checker(tmp_path)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    ("source", "prohibited_module"),
    [
        ("import tests\n", "tests"),
        ("import tests.helpers as helpers\n", "tests.helpers"),
        ("import os, tests.fixtures as fixtures\n", "tests.fixtures"),
        ("from tests import fixtures\n", "tests"),
        ("from tests.fixtures import example\n", "tests.fixtures"),
        ("import benchmarks\n", "benchmarks"),
        ("import benchmarks.corpus as corpus\n", "benchmarks.corpus"),
        ("from benchmarks import corpus\n", "benchmarks"),
        ("from benchmarks.corpus import example\n", "benchmarks.corpus"),
        ("import atlasrag.tests.helpers\n", "atlasrag.tests.helpers"),
        ("from atlasrag.benchmarks import corpus\n", "atlasrag.benchmarks"),
    ],
)
def test_prohibited_import_families_fail(
    tmp_path: Path, source: str, prohibited_module: str
) -> None:
    write_production_module(tmp_path, source)

    result = run_checker(tmp_path)

    assert result.returncode != 0
    assert (
        f"src/atlasrag/nested/module.py:1: forbidden import '{prohibited_module}'"
    ) in result.stderr


def test_comments_strings_and_similar_names_are_allowed(tmp_path: Path) -> None:
    write_production_module(
        tmp_path,
        '# import tests\nMESSAGE = "from benchmarks import corpus"\nimport tests_helpers\n',
    )

    result = run_checker(tmp_path)

    assert result.returncode == 0, result.stdout + result.stderr


def test_violations_are_reported_in_deterministic_path_and_line_order(
    tmp_path: Path,
) -> None:
    write_production_module(tmp_path, "\nimport tests\n", "z_last.py")
    write_production_module(tmp_path, "import benchmarks\n", "a_first.py")

    result = run_checker(tmp_path)

    assert result.returncode != 0
    assert result.stderr.splitlines() == [
        "src/atlasrag/nested/a_first.py:1: forbidden import 'benchmarks'",
        "src/atlasrag/nested/z_last.py:2: forbidden import 'tests'",
    ]


def test_invalid_production_syntax_fails_closed(tmp_path: Path) -> None:
    write_production_module(tmp_path, "def broken(:\n")

    result = run_checker(tmp_path)

    assert result.returncode != 0
    assert "src/atlasrag/nested/module.py:1: syntax error:" in result.stderr


@pytest.mark.parametrize(
    ("source", "prohibited_module"),
    [
        ("import atlasrag.graphs\n", "atlasrag.graphs"),
        ("from atlasrag.providers import cache\n", "atlasrag.providers"),
        ("from atlasrag import providers\n", "atlasrag.providers"),
        ("from ...providers import index\n", "atlasrag.providers"),
        ("import atlasrag.benchmarks\n", "atlasrag.benchmarks"),
    ],
)
def test_repositories_cannot_import_orchestration_provider_or_benchmark_layers(
    tmp_path: Path,
    source: str,
    prohibited_module: str,
) -> None:
    write_layer_module(tmp_path, "repositories", source)

    result = run_checker(tmp_path)

    assert result.returncode != 0
    assert (f"repository layer may not import '{prohibited_module}'") in result.stderr


@pytest.mark.parametrize(
    ("source", "prohibited_module"),
    [
        ("import atlasrag.repositories\n", "atlasrag.repositories"),
        ("from atlasrag.graphs import state\n", "atlasrag.graphs"),
        ("from atlasrag import repositories\n", "atlasrag.repositories"),
        ("from ...repositories import postgres\n", "atlasrag.repositories"),
        ("import atlasrag.benchmarks\n", "atlasrag.benchmarks"),
    ],
)
def test_providers_cannot_import_repository_graph_or_benchmark_layers(
    tmp_path: Path,
    source: str,
    prohibited_module: str,
) -> None:
    write_layer_module(tmp_path, "providers", source)

    result = run_checker(tmp_path)

    assert result.returncode != 0
    assert f"provider layer may not import '{prohibited_module}'" in result.stderr


def test_allowed_domain_and_same_layer_imports_pass(tmp_path: Path) -> None:
    write_layer_module(
        tmp_path,
        "repositories",
        "from atlasrag.domain import errors\n"
        "from atlasrag.repositories import postgres\n",
        "repository_module.py",
    )
    write_layer_module(
        tmp_path,
        "providers",
        "from atlasrag.domain import errors\nfrom atlasrag.providers import cache\n",
        "provider_module.py",
    )

    result = run_checker(tmp_path)

    assert result.returncode == 0, result.stdout + result.stderr


def test_repository_commit_calls_are_owned_only_by_uow(tmp_path: Path) -> None:
    write_layer_module(tmp_path, "repositories", "connection.commit()\n")

    result = run_checker(tmp_path)

    assert result.returncode != 0
    assert "repository commit is only allowed in uow.py" in result.stderr


def test_uow_commit_and_non_call_commit_references_are_allowed(tmp_path: Path) -> None:
    write_layer_module(
        tmp_path,
        "repositories",
        "connection.commit()\n",
        "uow.py",
    )
    write_layer_module(
        tmp_path,
        "repositories",
        "commit_callback = connection.commit\ncommit(connection)\n",
        "records.py",
    )

    result = run_checker(tmp_path)

    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize(
    ("layer", "source", "prohibited_module", "boundary_name"),
    [
        (
            "domain/ingestion",
            "import docling\n",
            "docling",
            "ingestion domain",
        ),
        (
            "domain/ingestion",
            "from mineru import parse\n",
            "mineru",
            "ingestion domain",
        ),
        (
            "providers/parsing",
            "from atlasrag.repositories import postgres\n",
            "atlasrag.repositories",
            "parsing provider",
        ),
        (
            "providers/parsing",
            "from atlasrag.services.ingestion import identity\n",
            "atlasrag.services",
            "parsing provider",
        ),
        (
            "services/ingestion",
            "from atlasrag.providers.index import milvus\n",
            "atlasrag.providers.index",
            "ingestion service",
        ),
        (
            "services/ingestion",
            "from atlasrag.providers.cache import redis\n",
            "atlasrag.providers.cache",
            "ingestion service",
        ),
        (
            "services/ingestion",
            "from atlasrag.graphs import state\n",
            "atlasrag.graphs",
            "ingestion service",
        ),
    ],
)
def test_stage3_layers_reject_forbidden_dependencies(
    tmp_path: Path,
    layer: str,
    source: str,
    prohibited_module: str,
    boundary_name: str,
) -> None:
    write_layer_module(tmp_path, layer, source)

    result = run_checker(tmp_path)

    assert result.returncode != 0
    assert f"{boundary_name} may not import '{prohibited_module}'" in result.stderr


@pytest.mark.parametrize("layer", ["providers/cache", "services/ingestion"])
@pytest.mark.parametrize("sdk", ["docling", "mineru"])
def test_parser_sdks_are_confined_to_parsing_providers(
    tmp_path: Path, layer: str, sdk: str
) -> None:
    write_layer_module(tmp_path, layer, f"import {sdk}\n")

    result = run_checker(tmp_path)

    assert result.returncode != 0
    assert f"parser SDK '{sdk}' is only allowed in parsing providers" in result.stderr


def test_lazy_parser_sdk_import_is_allowed_in_parsing_provider(
    tmp_path: Path,
) -> None:
    write_layer_module(
        tmp_path,
        "providers/parsing",
        "def load_sdk():\n    import docling\n    return docling\n",
    )

    result = run_checker(tmp_path)

    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize(
    "layer",
    ["runtime", "graphs", "services", "application", "domain"],
)
@pytest.mark.parametrize("forbidden", ["atlasrag.server", "atlasrag.cli"])
def test_core_layers_reject_server_and_cli_imports(
    tmp_path: Path, layer: str, forbidden: str
) -> None:
    write_layer_module(tmp_path, layer, f"import {forbidden}\n")

    result = run_checker(tmp_path)

    assert result.returncode != 0
    assert f"{layer} layer may not import '{forbidden}'" in result.stderr


@pytest.mark.parametrize(
    "module_name",
    [
        "__init__.py",
        "config.py",
        "schemas.py",
        "errors.py",
        "auth.py",
        "cancellation.py",
        "sessions.py",
        "events.py",
        "operations.py",
        "service.py",
    ],
)
@pytest.mark.parametrize("framework", ["fastapi", "starlette", "uvicorn"])
def test_framework_free_server_modules_reject_web_frameworks(
    tmp_path: Path, module_name: str, framework: str
) -> None:
    target = tmp_path / "src" / "atlasrag" / "server" / module_name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(f"import {framework}\n", encoding="utf-8")

    result = run_checker(tmp_path)

    assert result.returncode != 0
    assert (
        f"framework-independent server module may not import '{framework}'"
        in result.stderr
    )


def test_server_app_allows_fastapi_and_starlette(tmp_path: Path) -> None:
    target = tmp_path / "src" / "atlasrag" / "server" / "app.py"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("import fastapi\nimport starlette\n", encoding="utf-8")

    result = run_checker(tmp_path)

    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize(
    "forbidden",
    ["atlasrag.runtime.composition", "fastapi", "starlette", "uvicorn"],
)
def test_cli_module_rejects_heavy_and_web_imports(
    tmp_path: Path, forbidden: str
) -> None:
    target = tmp_path / "src" / "atlasrag" / "cli" / "main.py"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(f"import {forbidden}\n", encoding="utf-8")

    result = run_checker(tmp_path)

    assert result.returncode != 0
    assert f"cli module may not import '{forbidden}'" in result.stderr


@pytest.mark.parametrize("forbidden", ["fastapi", "starlette"])
def test_server_launcher_rejects_web_app_frameworks_and_allows_uvicorn(
    tmp_path: Path, forbidden: str
) -> None:
    target = tmp_path / "src" / "atlasrag" / "server" / "launcher.py"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("import uvicorn\n", encoding="utf-8")
    allowed_result = run_checker(tmp_path)
    assert allowed_result.returncode == 0, allowed_result.stdout + allowed_result.stderr

    target.write_text(f"import {forbidden}\n", encoding="utf-8")
    blocked_result = run_checker(tmp_path)
    assert blocked_result.returncode != 0
    assert (
        f"server launcher module may not import '{forbidden}'" in blocked_result.stderr
    )


@pytest.mark.parametrize(
    ("forbidden", "expected_prefix"),
    [
        ("atlasrag.providers.web", "atlasrag.providers.web"),
        ("atlasrag.providers.web.searxng", "atlasrag.providers.web"),
        ("atlasrag.services.web_evidence", "atlasrag.services.web_evidence"),
        ("atlasrag.graphs.web_evidence", "atlasrag.graphs.web_evidence"),
        (
            "atlasrag.providers.generation.deepseek",
            "atlasrag.providers.generation.deepseek",
        ),
        ("atlasrag.services.rag_core", "atlasrag.services.rag_core"),
        ("atlasrag.graphs.rag_core", "atlasrag.graphs.rag_core"),
        ("atlasrag.services.answer", "atlasrag.services.answer"),
        ("atlasrag.graphs.answer", "atlasrag.graphs.answer"),
        ("fastapi", "fastapi"),
        ("starlette", "starlette"),
        ("uvicorn", "uvicorn"),
    ],
)
def test_mcp_modules_reject_web_llm_and_web_framework_imports(
    tmp_path: Path, forbidden: str, expected_prefix: str
) -> None:
    target = tmp_path / "src" / "atlasrag" / "mcp" / "auth.py"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(f"import {forbidden}\n", encoding="utf-8")

    result = run_checker(tmp_path)

    assert result.returncode != 0
    assert f"mcp module may not import '{expected_prefix}'" in result.stderr


@pytest.mark.parametrize(
    "layer",
    ["runtime", "graphs", "services", "application", "domain"],
)
def test_core_layers_reject_mcp_imports(tmp_path: Path, layer: str) -> None:
    write_layer_module(tmp_path, layer, "import atlasrag.mcp\n")

    result = run_checker(tmp_path)

    assert result.returncode != 0
    assert f"{layer} layer may not import 'atlasrag.mcp'" in result.stderr
