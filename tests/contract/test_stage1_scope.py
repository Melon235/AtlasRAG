"""Frozen Stage 1 contracts with explicit Stage 2 infrastructure exceptions."""

from __future__ import annotations

import ast
import re
import sys
import tomllib
from pathlib import Path

import pytest

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
PRODUCTION_ROOT = REPOSITORY_ROOT / "src" / "atlasrag"
GRAPH_ROOT = PRODUCTION_ROOT / "graphs"

# These integrations belong to later stages. DeepSeek may be reached through
# native, LangChain, or OpenAI-compatible clients; SearXNG is MCP-backed.
FORBIDDEN_IMPORT_ROOTS = frozenset(
    {
        "benchmarks",
        "aiohttp",
        "builtins",
        "deepseek",
        "docling",
        "httpx",
        "importlib",
        "langchain_deepseek",
        "langchain_openai",
        "langgraph",
        "magic_pdf",
        "mcp",
        "mineru",
        "openai",
        "psycopg",
        "psycopg2",
        "pymilvus",
        "redis",
        "requests",
        "runpy",
        "searxng",
        "searxng_client",
        "socket",
        "subprocess",
        "tests",
        "torch",
        "urllib3",
        "websocket",
        "websockets",
    }
)
FORBIDDEN_IMPORT_MODULES = frozenset({"http.client", "urllib.request"})
ALLOWED_NON_STDLIB_IMPORT_ROOTS = frozenset({"atlasrag", "pydantic"})
FORBIDDEN_IMPORT_PREFIXES = (
    "deepseek",
    "docling",
    "mineru",
    "psycopg",
    "searxng",
    "torch",
)
EXPECTED_DECLARED_DISTRIBUTIONS = {
    "project.dependencies": frozenset(
        {
            "pydantic",
            "alembic",
            "psycopg",
            "redis",
            "pymilvus",
            "langgraph",
            "httpx",
            "fastapi",
            "uvicorn",
        }
    ),
    "dependency-groups.dev": frozenset(
        {"mypy", "pytest", "pytest-cov", "pytest-asyncio", "ruff"}
    ),
    "dependency-groups.parsing-docling": frozenset({"docling-slim"}),
    "dependency-groups.parsing-mineru": frozenset({"mineru"}),
    "dependency-groups.indexing-embedding": frozenset(
        {"torch", "transformers", "huggingface-hub"}
    ),
    "build-system.requires": frozenset({"setuptools"}),
}
EXPECTED_LOCKED_DISTRIBUTIONS = frozenset(
    {
        "accelerate",
        "aiofiles",
        "aiosqlite",
        "alembic",
        "annotated-doc",
        "annotated-types",
        "anyio",
        "async-timeout",
        "atlasrag",
        "attrs",
        "beautifulsoup4",
        "brotli",
        "cachetools",
        "certifi",
        "cffi",
        "charset-normalizer",
        "click",
        "cobble",
        "colorama",
        "coverage",
        "cryptography",
        "defusedxml",
        "distro",
        "doclang",
        "docling-core",
        "docling-slim",
        "docvortex",
        "et-xmlfile",
        "fastapi",
        "filelock",
        "filetype",
        "flatbuffers",
        "fonttools",
        "fsspec",
        "ftfy",
        "gradio",
        "gradio-client",
        "groovy",
        "grpcio",
        "h11",
        "hf-gradio",
        "hf-xet",
        "httpcore",
        "httpx",
        "httpx-retries",
        "huggingface-hub",
        "idna",
        "iniconfig",
        "jieba",
        "jinja2",
        "jiter",
        "json-repair",
        "jsonref",
        "jsonschema",
        "jsonschema-specifications",
        "langcodes",
        "latex2mathml",
        "librt",
        "loguru",
        "lxml",
        "magika",
        "mako",
        "mammoth",
        "markdown-it-py",
        "markupsafe",
        "mathml2omml",
        "mdurl",
        "metafile-render",
        "mineru",
        "mineru-llama-cpp",
        "mineru-vl-utils",
        "modelscope",
        "modelscope-hub",
        "mpmath",
        "mypy",
        "mypy-extensions",
        "networkx",
        "nh3",
        "numpy",
        "olefile",
        "onnxruntime",
        "openai",
        "openpyxl",
        "opentelemetry-api",
        "orjson",
        "packaging",
        "pandas",
        "pathspec",
        "pillow",
        "pluggy",
        "protobuf",
        "psutil",
        "psycopg",
        "psycopg-binary",
        "psycopg-pool",
        "pyclipper",
        "pycparser",
        "pydantic",
        "pydantic-core",
        "pydantic-settings",
        "pydub",
        "pygments",
        "pylatexenc",
        "pymilvus",
        "pypdf",
        "pypdfium2",
        "pypptx-with-oxml",
        "pytest",
        "pytest-asyncio",
        "pytest-cov",
        "python-dateutil",
        "python-docx",
        "python-dotenv",
        "python-multipart",
        "python-pptx",
        "pytz",
        "pyyaml",
        "redis",
        "referencing",
        "regex",
        "reportlab",
        "requests",
        "resvg-py",
        "rich",
        "rl-accel",
        "rpds-py",
        "ruff",
        "safehttpx",
        "safetensors",
        "semantic-version",
        "setuptools",
        "shapely",
        "shellingham",
        "six",
        "sniffio",
        "soupsieve",
        "sqlalchemy",
        "starlette",
        "sympy",
        "tabulate",
        "tinycss2",
        "tokenizers",
        "tomli",
        "tomlkit",
        "torch",
        "torchvision",
        "tqdm",
        "transformers",
        "typer",
        "typing-extensions",
        "typing-inspection",
        "tzdata",
        "urllib3",
        "uvicorn",
        "watchfiles",
        "wcwidth",
        "webencodings",
        "win32-setctime",
        "xlsxwriter",
        "ziafont",
        "ziamath",
    }
)
# Approved Stage 4 LangGraph transitives and optional CUDA 12.6 runtime.
# Keep this explicit: unrelated locked distributions must still fail closed.
EXPECTED_LOCKED_DISTRIBUTIONS |= frozenset(
    {
        "cuda-bindings",
        "cuda-pathfinder",
        "cuda-toolkit",
        "httpcore2",
        "httpx2",
        "jsonpatch",
        "jsonpointer",
        "langchain-core",
        "langchain-protocol",
        "langgraph",
        "langgraph-checkpoint",
        "langgraph-prebuilt",
        "langgraph-sdk",
        "langsmith",
        "nvidia-cublas-cu12",
        "nvidia-cuda-cupti-cu12",
        "nvidia-cuda-nvrtc-cu12",
        "nvidia-cuda-runtime-cu12",
        "nvidia-cudnn-cu12",
        "nvidia-cufft-cu12",
        "nvidia-cufile-cu12",
        "nvidia-curand-cu12",
        "nvidia-cusolver-cu12",
        "nvidia-cusparse-cu12",
        "nvidia-cusparselt-cu12",
        "nvidia-nccl-cu12",
        "nvidia-nvjitlink-cu12",
        "nvidia-nvshmem-cu12",
        "nvidia-nvtx-cu12",
        "ormsgpack",
        "requests-toolbelt",
        "tenacity",
        "triton",
        "truststore",
        "uuid-utils",
        "websockets",
        "xxhash",
        "zstandard",
    }
)

EXPECTED_GRAPH_FILES = frozenset(
    {
        "__init__.py",
        "state/__init__.py",
        "state/answer.py",
        "state/local_evidence.py",
        "state/rag_core.py",
        "state/retrieval.py",
        "state/web_evidence.py",
        "indexing/__init__.py",
        "indexing/contracts.py",
        "indexing/state.py",
        "indexing/document_build.py",
        "indexing/sync_state.py",
        "indexing/sync_contracts.py",
        "indexing/index_graph.py",
        "local_evidence/__init__.py",
        "local_evidence/subgraph.py",
        "web_evidence/__init__.py",
        "web_evidence/subgraph.py",
        "answer/__init__.py",
        "answer/subgraph.py",
        "rag_core/__init__.py",
        "rag_core/subgraph.py",
        "retrieval/__init__.py",
        "retrieval/graph.py",
    }
)
EXPECTED_PRODUCTION_FILES = frozenset(
    {
        "__init__.py",
        "_canonical.py",
        "application/__init__.py",
        "application/hashing.py",
        "config/__init__.py",
        "config/fingerprint.py",
        "config/models.py",
        "domain/__init__.py",
        "domain/answer.py",
        "domain/base.py",
        "domain/enums.py",
        "domain/errors.py",
        "domain/evidence.py",
        "domain/requests.py",
        "domain/results.py",
        "domain/retrieval.py",
        "domain/trace.py",
        "domain/web.py",
        "graphs/__init__.py",
        "graphs/state/__init__.py",
        "graphs/state/answer.py",
        "graphs/state/local_evidence.py",
        "graphs/state/rag_core.py",
        "graphs/state/retrieval.py",
        "graphs/state/web_evidence.py",
        "observability/__init__.py",
        "providers/__init__.py",
        "repositories/__init__.py",
        "runtime/__init__.py",
        "services/__init__.py",
    }
)
STAGE10_PRODUCTION_FILES = frozenset(
    {
        "runtime/cache_freshness.py",
        "runtime/composition.py",
        "runtime/config.py",
        "runtime/coordinator.py",
        "runtime/gate.py",
        "runtime/health.py",
        "runtime/maintenance.py",
        "runtime/modes.py",
        "runtime/ownership.py",
        "runtime/production.py",
        "runtime/resources.py",
        "runtime/tasks.py",
        "services/sync/source_safety.py",
    }
)
STAGE11_PRODUCTION_FILES = frozenset(
    {
        "cli/__init__.py",
        "cli/main.py",
        "runtime/observation.py",
        "server/__init__.py",
        "server/app.py",
        "server/auth.py",
        "server/cancellation.py",
        "server/config.py",
        "server/errors.py",
        "server/events.py",
        "server/launcher.py",
        "server/operations.py",
        "server/schemas.py",
        "server/service.py",
        "server/sessions.py",
    }
)
STAGE12_PRODUCTION_FILES = frozenset(
    {
        "server/web/__init__.py",
    }
)
STAGE13_PRODUCTION_FILES = frozenset(
    {
        "domain/mcp.py",
        "mcp/__init__.py",
        "mcp/config.py",
        "mcp/auth.py",
        "mcp/cache.py",
        "mcp/revalidation.py",
        "mcp/service.py",
        "mcp/server.py",
        "mcp/directory_files.py",
        "mcp/parsers.py",
        "mcp/_pdf.py",
        "mcp/local_runtime.py",
        "mcp/stdlib_parser.py",
        "mcp/bootstrap.py",
        "repositories/postgres/domain_security.py",
    }
)
STAGE2_PRODUCTION_FILES = frozenset(
    {
        "providers/cache/__init__.py",
        "providers/cache/keys.py",
        "providers/cache/models.py",
        "providers/cache/redis.py",
        "providers/index/__init__.py",
        "providers/index/milvus.py",
        "providers/index/models.py",
        "providers/index/schema.py",
        "repositories/postgres/__init__.py",
        "repositories/postgres/chunks.py",
        "repositories/postgres/documents.py",
        "repositories/postgres/elements.py",
        "repositories/postgres/errors.py",
        "repositories/postgres/locks.py",
        "repositories/postgres/pool.py",
        "repositories/postgres/records.py",
        "repositories/postgres/runtime_metadata.py",
        "repositories/postgres/uow.py",
    }
)
EXPECTED_PRODUCTION_FILES |= STAGE2_PRODUCTION_FILES
STAGE3_PRODUCTION_FILES = frozenset(
    {
        "domain/ingestion/__init__.py",
        "domain/ingestion/chunks.py",
        "domain/ingestion/document.py",
        "domain/ingestion/elements.py",
        "domain/ingestion/enums.py",
        "domain/ingestion/source.py",
        "domain/ingestion/validation.py",
        "providers/parsing/__init__.py",
        "providers/parsing/base.py",
        "providers/parsing/docling.py",
        "providers/parsing/markdown.py",
        "providers/parsing/mineru.py",
        "providers/parsing/mineru_normalizer.py",
        "providers/parsing/routing.py",
        "providers/parsing/text.py",
        "services/ingestion/__init__.py",
        "services/ingestion/analysis.py",
        "services/ingestion/candidate.py",
        "services/ingestion/chunking.py",
        "services/ingestion/identity.py",
        "services/ingestion/mapping.py",
        "services/ingestion/persistence.py",
        "services/ingestion/source_guard.py",
        "services/ingestion/validation.py",
    }
)
STAGE4_PRODUCTION_FILES = frozenset(
    {
        "application/document_build.py",
        "graphs/indexing/__init__.py",
        "graphs/indexing/contracts.py",
        "graphs/indexing/state.py",
        "graphs/indexing/document_build.py",
        "services/indexing/build.py",
        "providers/index/projection.py",
        "providers/embedding/__init__.py",
        "providers/embedding/base.py",
        "providers/embedding/profile.py",
        "providers/embedding/qwen.py",
        "domain/indexing/__init__.py",
        "domain/indexing/failures.py",
        "domain/indexing/models.py",
        "domain/ingestion/failures.py",
        "services/indexing/__init__.py",
        "services/indexing/representation.py",
        "services/indexing/ports.py",
        "services/indexing/canonical.py",
        "services/indexing/records.py",
        "services/indexing/candidate.py",
        "services/indexing/verification.py",
        "services/indexing/failure.py",
        "services/indexing/publication.py",
    }
)
STAGE8_PRODUCTION_FILES = frozenset(
    {
        "application/rag_core.py",
        "application/retrieval.py",
        "domain/observation.py",
        "graphs/rag_core/__init__.py",
        "graphs/rag_core/subgraph.py",
        "graphs/retrieval/__init__.py",
        "graphs/retrieval/graph.py",
        "services/cache/__init__.py",
        "services/cache/policy.py",
        "services/cache/session.py",
        "services/rag_core/__init__.py",
        "services/rag_core/query.py",
        "services/rag_core/routing.py",
        "services/rag_core/boundary.py",
        "services/rag_core/completion.py",
    }
)
STAGE7_PRODUCTION_FILES = frozenset(
    {
        "application/answer.py",
        "application/web_evidence.py",
        "graphs/answer/__init__.py",
        "graphs/answer/subgraph.py",
        "graphs/web_evidence/__init__.py",
        "graphs/web_evidence/subgraph.py",
        "providers/generation/__init__.py",
        "providers/generation/base.py",
        "providers/generation/deepseek.py",
        "providers/web/__init__.py",
        "providers/web/base.py",
        "providers/web/fetch.py",
        "providers/web/sanitize.py",
        "providers/web/searxng.py",
        "services/answer/__init__.py",
        "services/answer/ports.py",
        "services/answer/profile.py",
        "services/answer/generation_input.py",
        "services/answer/compression.py",
        "services/answer/review.py",
        "services/answer/citations.py",
        "services/web_evidence/__init__.py",
        "services/web_evidence/ports.py",
        "services/web_evidence/profile.py",
        "services/web_evidence/service.py",
    }
)
STAGE6_PRODUCTION_FILES = frozenset(
    {
        "application/local_evidence.py",
        "graphs/local_evidence/__init__.py",
        "graphs/local_evidence/subgraph.py",
        "providers/reranker/__init__.py",
        "providers/reranker/base.py",
        "providers/reranker/bge.py",
        "services/local_evidence/__init__.py",
        "services/local_evidence/profile.py",
        "services/local_evidence/ports.py",
        "services/local_evidence/scope.py",
        "services/local_evidence/retrieval.py",
        "services/local_evidence/fusion.py",
        "services/local_evidence/reranking.py",
        "services/local_evidence/selection.py",
        "services/local_evidence/parent_context.py",
        "services/local_evidence/sufficiency.py",
        "services/local_evidence/service.py",
    }
)
STAGE5_PRODUCTION_FILES = frozenset(
    {
        "application/index_sync.py",
        "graphs/indexing/sync_state.py",
        "graphs/indexing/sync_contracts.py",
        "graphs/indexing/index_graph.py",
        "services/sync/__init__.py",
        "services/sync/models.py",
        "services/sync/failures.py",
        "services/sync/ports.py",
        "services/sync/scanner.py",
        "services/sync/snapshot.py",
        "services/sync/planner.py",
        "services/sync/reconciliation.py",
        "services/sync/recovery.py",
        "services/sync/current_repair.py",
        "services/sync/execution.py",
        "services/sync/deletion.py",
        "services/sync/verification.py",
        "services/sync/results.py",
    }
)
STAGE2_DRIVER_LAYERS = {
    "psycopg": "repositories/postgres/",
    "psycopg_pool": "repositories/postgres/",
    "redis": "providers/cache/",
    "pymilvus": "providers/index/",
}
STAGE3_DRIVER_LAYERS = {
    "docling": "providers/parsing/",
    "mineru": "providers/parsing/",
}
STUB_ONLY_PACKAGES = (
    "observability",
    "providers",
    "repositories",
    "services",
)
ALLOWED_BOUNDARY_INITIALIZERS = frozenset(
    {
        *(f"{package}/__init__.py" for package in STUB_ONLY_PACKAGES),
        "runtime/__init__.py",
    }
)
FORBIDDEN_IMPLEMENTATION_PATH_PARTS = frozenset(
    {"backend", "backends", "business", "client", "clients", "provider", "providers"}
)
_DISTRIBUTION_NAME = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)")
_PATH_TOKEN = re.compile(r"[A-Za-z0-9]+")


def _normalized_distribution_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name.casefold())


@pytest.mark.parametrize("sdk", ["torch", "transformers", "huggingface_hub"])
def test_embedding_sdk_allowed_only_in_exact_qwen_module(sdk: str) -> None:
    assert not _source_import_violations(
        f"import {sdk}", Path("src/atlasrag/providers/embedding/qwen.py")
    )
    for name in (
        "providers/embedding/base.py",
        "providers/embedding/profile.py",
        "providers/embedding/unknown.py",
        "providers/parsing/unknown.py",
        "services/indexing/representation.py",
        "domain/indexing/models.py",
    ):
        assert _source_import_violations(f"import {sdk}", Path("src/atlasrag") / name)


@pytest.mark.parametrize(
    "sdk", ["httpx", "requests", "openai", "langgraph", "tests", "unapproved_sdk"]
)
def test_qwen_module_is_not_a_general_import_exemption(sdk: str) -> None:
    assert _source_import_violations(
        f"import {sdk}", Path("src/atlasrag/providers/embedding/qwen.py")
    )


@pytest.mark.parametrize("absolute", [False, True], ids=["relative", "absolute"])
@pytest.mark.parametrize(
    ("relative_path", "source", "allowed"),
    [
        (
            "src/atlasrag/graphs/indexing/document_build.py",
            "from langgraph.graph import StateGraph",
            True,
        ),
        (
            "src/atlasrag/graphs/indexing/document_build.py",
            "from langgraph.graph.state import CompiledStateGraph",
            True,
        ),
        (
            "src/atlasrag/graphs/indexing/other.py",
            "from langgraph.graph import StateGraph",
            False,
        ),
        (
            "src/atlasrag/graphs/indexing/document_build.py",
            "from langgraph.checkpoint.memory import MemorySaver",
            False,
        ),
    ],
)
def test_build_graph_import_exception_is_exact_for_both_path_forms(
    absolute: bool, relative_path: str, source: str, allowed: bool
) -> None:
    path = Path(relative_path)
    if absolute:
        path = REPOSITORY_ROOT / path
    assert bool(_source_import_violations(source, path)) is not allowed


def test_build_graph_import_exception_rejects_external_same_named_file(
    tmp_path: Path,
) -> None:
    path = tmp_path / "src/atlasrag/graphs/indexing/document_build.py"
    assert _source_import_violations("from langgraph.graph import StateGraph", path)


def test_embedding_import_exception_rejects_external_same_named_file(
    tmp_path: Path,
) -> None:
    path = tmp_path / "src/atlasrag/providers/embedding/qwen.py"
    assert _source_import_violations("import torch", path)


def test_embedding_files_are_an_exact_manifest(tmp_path: Path) -> None:
    path = tmp_path / "providers/embedding/unapproved.py"
    path.parent.mkdir(parents=True)
    path.write_text("", encoding="utf-8")
    assert any(
        "providers/embedding/unapproved.py" in item
        for item in _production_manifest_violations(tmp_path)
    )


def _is_forbidden_import(module_name: str, path: Path | None = None) -> bool:
    normalized = module_name.casefold()
    root = normalized.partition(".")[0].replace("-", "_")
    if root == "langgraph" and path is not None:
        relative_path = (
            path.relative_to(REPOSITORY_ROOT)
            if path.is_absolute() and path.is_relative_to(REPOSITORY_ROOT)
            else path
        )
        approved_paths = {
            "src/atlasrag/graphs/indexing/document_build.py",
            "src/atlasrag/graphs/indexing/index_graph.py",
            "src/atlasrag/graphs/local_evidence/subgraph.py",
            "src/atlasrag/graphs/web_evidence/subgraph.py",
            "src/atlasrag/graphs/answer/subgraph.py",
            "src/atlasrag/graphs/rag_core/subgraph.py",
            "src/atlasrag/graphs/retrieval/graph.py",
        }
        return not (
            relative_path.as_posix() in approved_paths
            and module_name
            in {
                "langgraph.graph",
                "langgraph.graph.START",
                "langgraph.graph.END",
                "langgraph.graph.StateGraph",
                "langgraph.graph.state",
                "langgraph.graph.state.CompiledStateGraph",
            }
        )
    if normalized == "http.client" or normalized.startswith("http.client."):
        if path is None:
            return True
        relative_path = (
            path.relative_to(REPOSITORY_ROOT)
            if path.is_absolute() and path.is_relative_to(REPOSITORY_ROOT)
            else path
        )
        return relative_path.as_posix() != "src/atlasrag/providers/web/fetch.py"
    if root in {"httpx", "socket"}:
        if path is None:
            return True
        relative_path = (
            path.relative_to(REPOSITORY_ROOT)
            if path.is_absolute() and path.is_relative_to(REPOSITORY_ROOT)
            else path
        )
        allowed = (
            {"src/atlasrag/providers/web/fetch.py"}
            if root
            in {
                "http.client",
                "socket",
            }
            else {
                "src/atlasrag/cli/main.py",
                "src/atlasrag/providers/web/searxng.py",
                "src/atlasrag/providers/generation/deepseek.py",
                "src/atlasrag/runtime/composition.py",
            }
        )
        return relative_path.as_posix() not in allowed
    if root == "uvicorn":
        if path is None:
            return True
        relative_path = (
            path.relative_to(REPOSITORY_ROOT)
            if path.is_absolute() and path.is_relative_to(REPOSITORY_ROOT)
            else path
        )
        return relative_path.as_posix() != "src/atlasrag/server/launcher.py"
    if root in {"fastapi", "starlette"}:
        if path is None:
            return True
        relative_path = (
            path.relative_to(REPOSITORY_ROOT)
            if path.is_absolute() and path.is_relative_to(REPOSITORY_ROOT)
            else path
        )
        return relative_path.as_posix() != "src/atlasrag/server/app.py"
    if normalized in {"importlib.resources", "importlib.resources.files"}:
        if path is None:
            return True
        relative_path = (
            path.relative_to(REPOSITORY_ROOT)
            if path.is_absolute() and path.is_relative_to(REPOSITORY_ROOT)
            else path
        )
        return relative_path.as_posix() != "src/atlasrag/server/app.py"
    if root in {"torch", "transformers", "huggingface_hub"}:
        if path is None:
            return True
        relative_path = (
            path.relative_to(REPOSITORY_ROOT)
            if path.is_absolute() and path.is_relative_to(REPOSITORY_ROOT)
            else path
        )
        return relative_path.as_posix() not in {
            "src/atlasrag/providers/embedding/qwen.py",
            "src/atlasrag/providers/reranker/bge.py",
        }
    driver_layers = STAGE2_DRIVER_LAYERS | STAGE3_DRIVER_LAYERS
    if path is not None and root in driver_layers:
        parts = path.parts
        relative = (
            Path(*parts[parts.index("atlasrag") + 1 :]).as_posix()
            if "atlasrag" in parts
            else path.as_posix()
        )
        return not (
            relative.startswith(driver_layers[root])
            or relative == "runtime/composition.py"
        )
    explicitly_forbidden = (
        root in FORBIDDEN_IMPORT_ROOTS
        or root.startswith(FORBIDDEN_IMPORT_PREFIXES)
        or any(
            normalized == forbidden or normalized.startswith(f"{forbidden}.")
            for forbidden in FORBIDDEN_IMPORT_MODULES
        )
    )
    return explicitly_forbidden or (
        root not in sys.stdlib_module_names
        and root not in ALLOWED_NON_STDLIB_IMPORT_ROOTS
    )


def _dynamic_import_aliases(
    tree: ast.Module,
) -> tuple[set[str], set[str], set[str], set[str]]:
    importlib_aliases: set[str] = set()
    import_module_aliases: set[str] = set()
    builtins_aliases: set[str] = set()
    builtin_import_aliases = {"__import__"}

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for imported in node.names:
                if imported.name == "importlib" or imported.name.startswith(
                    "importlib."
                ):
                    importlib_aliases.add(imported.asname or "importlib")
                elif imported.name == "builtins":
                    builtins_aliases.add(imported.asname or imported.name)
        elif (
            isinstance(node, ast.ImportFrom)
            and node.level == 0
            and node.module == "importlib"
        ):
            for imported in node.names:
                if imported.name == "import_module":
                    import_module_aliases.add(imported.asname or imported.name)
        elif (
            isinstance(node, ast.ImportFrom)
            and node.level == 0
            and node.module == "builtins"
        ):
            for imported in node.names:
                if imported.name == "__import__":
                    builtin_import_aliases.add(imported.asname or imported.name)

    return (
        importlib_aliases,
        import_module_aliases,
        builtins_aliases,
        builtin_import_aliases,
    )


def _dynamic_import_reference_name(
    tree: ast.Module, expression: ast.expr
) -> str | None:
    (
        importlib_aliases,
        import_module_aliases,
        builtins_aliases,
        builtin_import_aliases,
    ) = _dynamic_import_aliases(tree)
    if (
        isinstance(expression, ast.Name)
        and isinstance(expression.ctx, ast.Load)
        and expression.id in (import_module_aliases | builtin_import_aliases)
    ):
        return expression.id
    if not isinstance(expression, ast.Attribute) or not isinstance(
        expression.ctx, ast.Load
    ):
        return None
    if not isinstance(expression.value, ast.Name):
        return None
    if expression.attr == "import_module" and expression.value.id in importlib_aliases:
        return f"{expression.value.id}.{expression.attr}"
    if expression.attr == "__import__" and expression.value.id in builtins_aliases:
        return f"{expression.value.id}.{expression.attr}"
    return None


def _imported_module_names(node: ast.Import | ast.ImportFrom) -> tuple[str, ...]:
    if isinstance(node, ast.Import):
        return tuple(imported.name for imported in node.names)
    if node.level != 0 or node.module is None:
        return ()
    return (node.module,) + tuple(
        f"{node.module}.{imported.name}"
        for imported in node.names
        if imported.name != "*"
    )


def _source_import_violations(source: str, path: Path) -> tuple[str, ...]:
    tree = ast.parse(source, filename=path.as_posix())
    violations: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            for module_name in _imported_module_names(node):
                if _is_forbidden_import(module_name, path):
                    violations.append(
                        f"{path.as_posix()}:{node.lineno}: forbidden import "
                        f"{module_name!r}"
                    )
        elif isinstance(node, (ast.Name, ast.Attribute)):
            reference_name = _dynamic_import_reference_name(tree, node)
            if reference_name is not None:
                violations.append(
                    f"{path.as_posix()}:{node.lineno}: dynamic import "
                    f"callable {reference_name!r} is forbidden"
                )
    return tuple(violations)


def _production_import_violations(
    production_root: Path, repository_root: Path
) -> tuple[str, ...]:
    violations: list[str] = []
    for path in sorted(production_root.rglob("*.py")):
        relative_path = path.relative_to(repository_root)
        violations.extend(
            _source_import_violations(path.read_text(encoding="utf-8"), relative_path)
        )
    return tuple(violations)


def _production_manifest_violations(production_root: Path) -> tuple[str, ...]:
    actual_files = frozenset(
        path.relative_to(production_root).as_posix()
        for path in production_root.rglob("*.py")
    )
    violations: list[str] = []
    allowed_files = (
        EXPECTED_PRODUCTION_FILES
        | STAGE3_PRODUCTION_FILES
        | STAGE4_PRODUCTION_FILES
        | STAGE5_PRODUCTION_FILES
        | STAGE6_PRODUCTION_FILES
        | STAGE7_PRODUCTION_FILES
        | STAGE8_PRODUCTION_FILES
        | STAGE10_PRODUCTION_FILES
        | STAGE11_PRODUCTION_FILES
        | STAGE12_PRODUCTION_FILES
        | STAGE13_PRODUCTION_FILES
    )
    if unexpected := sorted(actual_files - allowed_files):
        violations.append(f"unexpected production files: {unexpected}")
    if missing := sorted(EXPECTED_PRODUCTION_FILES - actual_files):
        violations.append(f"missing production files: {missing}")
    return tuple(violations)


def _dependency_names(specifications: object, context: str) -> frozenset[str]:
    assert isinstance(specifications, list), f"{context} must be a list"
    names: set[str] = set()
    for specification in specifications:
        assert isinstance(specification, str), f"{context} entries must be strings"
        match = _DISTRIBUTION_NAME.match(specification)
        assert match is not None, f"unable to parse dependency: {specification!r}"
        names.add(_normalized_distribution_name(match.group(1)))
    return frozenset(names)


def _declared_dependency_groups(
    pyproject_path: Path,
) -> dict[str, frozenset[str]]:
    document = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))
    project = document.get("project", {})
    dependency_groups = document.get("dependency-groups", {})
    build_system = document.get("build-system", {})
    assert isinstance(project, dict)
    assert isinstance(dependency_groups, dict)
    assert isinstance(build_system, dict)

    groups = {
        "project.dependencies": _dependency_names(
            project.get("dependencies", []), "project.dependencies"
        ),
        "build-system.requires": _dependency_names(
            build_system.get("requires", []), "build-system.requires"
        ),
    }

    optional = project.get("optional-dependencies", {})
    assert isinstance(optional, dict)
    for group_name, specifications in optional.items():
        assert isinstance(group_name, str)
        context = f"project.optional-dependencies.{group_name}"
        groups[context] = _dependency_names(specifications, context)

    for group_name, specifications in dependency_groups.items():
        assert isinstance(group_name, str)
        context = f"dependency-groups.{group_name}"
        groups[context] = _dependency_names(specifications, context)

    return groups


def _manifest_delta(
    actual: dict[str, frozenset[str]], expected: dict[str, frozenset[str]]
) -> list[str]:
    violations: list[str] = []
    for context in sorted(actual.keys() | expected.keys()):
        actual_names = actual.get(context, frozenset())
        expected_names = expected.get(context, frozenset())
        violations.extend(
            f"{context}: unexpected {name}"
            for name in sorted(actual_names - expected_names)
        )
        violations.extend(
            f"{context}: missing {name}"
            for name in sorted(expected_names - actual_names)
        )
    return violations


def _locked_dependency_names(lock_path: Path) -> tuple[str, ...]:
    document = tomllib.loads(lock_path.read_text(encoding="utf-8"))
    packages = document.get("package", [])
    assert isinstance(packages, list)

    names: list[str] = []
    for package in packages:
        assert isinstance(package, dict)
        name = package.get("name")
        assert isinstance(name, str)
        names.append(name)
    return tuple(names)


def _dependency_manifest_violations(
    pyproject_path: Path, lock_path: Path
) -> dict[str, list[str]]:
    locked = {
        _normalized_distribution_name(name)
        for name in _locked_dependency_names(lock_path)
    }
    violations = {
        pyproject_path.name: _manifest_delta(
            _declared_dependency_groups(pyproject_path),
            EXPECTED_DECLARED_DISTRIBUTIONS,
        ),
        lock_path.name: [
            *(
                f"unexpected {name}"
                for name in sorted(locked - EXPECTED_LOCKED_DISTRIBUTIONS)
            ),
            *(
                f"missing {name}"
                for name in sorted(EXPECTED_LOCKED_DISTRIBUTIONS - locked)
            ),
        ],
    }
    return {source: names for source, names in violations.items() if names}


def _is_docstring(node: ast.stmt) -> bool:
    return (
        isinstance(node, ast.Expr)
        and isinstance(node.value, ast.Constant)
        and isinstance(node.value.value, str)
    )


def _stub_package_violations(production_root: Path) -> tuple[str, ...]:
    violations: list[str] = []
    for package_name in STUB_ONLY_PACKAGES:
        package_root = production_root / package_name
        actual_files = {
            path.relative_to(package_root).as_posix()
            for path in package_root.rglob("*.py")
        }
        allowed_files = {"__init__.py"} | {
            path.removeprefix(f"{package_name}/")
            for path in STAGE2_PRODUCTION_FILES
            | STAGE3_PRODUCTION_FILES
            | STAGE4_PRODUCTION_FILES
            | STAGE5_PRODUCTION_FILES
            | STAGE6_PRODUCTION_FILES
            | STAGE7_PRODUCTION_FILES
            | STAGE8_PRODUCTION_FILES
            | STAGE10_PRODUCTION_FILES
            | STAGE13_PRODUCTION_FILES
            if path.startswith(f"{package_name}/")
        }
        if unexpected := actual_files - allowed_files:
            violations.append(
                f"{package_name}: unexpected package files: {sorted(unexpected)}"
            )

        initializer = package_root / "__init__.py"
        if not initializer.is_file():
            continue
        relative_path = initializer.relative_to(production_root).as_posix()
        tree = ast.parse(
            initializer.read_text(encoding="utf-8"), filename=relative_path
        )
        if len(tree.body) != 1 or not _is_docstring(tree.body[0]):
            violations.append(
                f"{relative_path}: initializer must contain only a module docstring"
            )
    return tuple(violations)


def test_production_python_file_manifest_is_frozen() -> None:
    violations = _production_manifest_violations(PRODUCTION_ROOT)

    assert not violations, "Stage 1 production manifest changed:\n" + "\n".join(
        violations
    )


def test_production_has_no_deferred_static_or_dynamic_imports() -> None:
    violations = _production_import_violations(PRODUCTION_ROOT, REPOSITORY_ROOT)

    assert not violations, "deferred Stage 1 imports found:\n" + "\n".join(
        sorted(violations)
    )


def test_dependency_manifests_have_no_deferred_runtime_packages() -> None:
    violations = _dependency_manifest_violations(
        REPOSITORY_ROOT / "pyproject.toml", REPOSITORY_ROOT / "uv.lock"
    )

    assert not violations, f"deferred Stage 1 dependencies found: {violations}"


def test_graph_package_contains_frozen_states_and_exact_part_i_build_modules() -> None:
    actual_files = frozenset(
        path.relative_to(GRAPH_ROOT).as_posix() for path in GRAPH_ROOT.rglob("*.py")
    )
    assert actual_files == EXPECTED_GRAPH_FILES, (
        f"unexpected graph files: {sorted(actual_files - EXPECTED_GRAPH_FILES)}; "
        f"missing graph files: {sorted(EXPECTED_GRAPH_FILES - actual_files)}"
    )

    violations: list[str] = []
    for path in sorted(GRAPH_ROOT.rglob("*.py")):
        relative_path = path.relative_to(REPOSITORY_ROOT).as_posix()
        if path.relative_to(GRAPH_ROOT).as_posix() in {
            "indexing/contracts.py",
            "indexing/document_build.py",
            "indexing/sync_contracts.py",
            "indexing/index_graph.py",
            "local_evidence/subgraph.py",
            "web_evidence/subgraph.py",
            "answer/subgraph.py",
            "rag_core/subgraph.py",
            "retrieval/graph.py",
        }:
            # These exact internal Part I modules are executable. Their import
            # and plumbing boundaries are checked by the production checker.
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=relative_path)
        is_state_schema = (
            path.parent.name == "state" and path.name != "__init__.py"
        ) or path.relative_to(GRAPH_ROOT).as_posix() in {
            "indexing/state.py",
            "indexing/sync_state.py",
        }

        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                violations.append(
                    f"{relative_path}:{node.lineno}: executable function is not declarative State"
                )
            elif isinstance(node, ast.Call):
                violations.append(
                    f"{relative_path}:{node.lineno}: call expression is not declarative State"
                )

        if is_state_schema:
            for node in tree.body:
                if not isinstance(
                    node, (ast.Import, ast.ImportFrom, ast.ClassDef)
                ) and not _is_docstring(node):
                    violations.append(
                        f"{relative_path}:{node.lineno}: unexpected top-level "
                        f"{type(node).__name__}"
                    )
                if isinstance(node, ast.ClassDef):
                    if not any(
                        isinstance(base, ast.Name) and base.id == "TypedDict"
                        for base in node.bases
                    ):
                        violations.append(
                            f"{relative_path}:{node.lineno}: {node.name} is not a TypedDict"
                        )
                    for member in node.body:
                        if not isinstance(member, ast.AnnAssign) and not _is_docstring(
                            member
                        ):
                            violations.append(
                                f"{relative_path}:{member.lineno}: {node.name} contains "
                                f"non-declarative {type(member).__name__}"
                            )

    assert not violations, "graph execution/business logic found:\n" + "\n".join(
        sorted(violations)
    )


def test_stub_only_packages_remain_docstring_only() -> None:
    violations = _stub_package_violations(PRODUCTION_ROOT)

    assert not violations, (
        "Stage 1 implementation package is no longer a stub:\n" + "\n".join(violations)
    )


def test_no_backend_client_provider_or_business_modules_exist() -> None:
    violations: list[str] = []
    for path in sorted(PRODUCTION_ROOT.rglob("*.py")):
        relative_path = path.relative_to(PRODUCTION_ROOT).as_posix()
        if relative_path in (
            ALLOWED_BOUNDARY_INITIALIZERS
            | STAGE2_PRODUCTION_FILES
            | STAGE3_PRODUCTION_FILES
            | STAGE4_PRODUCTION_FILES
            | STAGE5_PRODUCTION_FILES
            | STAGE6_PRODUCTION_FILES
            | STAGE7_PRODUCTION_FILES
            | STAGE8_PRODUCTION_FILES
            | STAGE10_PRODUCTION_FILES
            | STAGE11_PRODUCTION_FILES
            | STAGE12_PRODUCTION_FILES
            | STAGE13_PRODUCTION_FILES
        ):
            continue
        tokens = {
            token.casefold()
            for part in path.relative_to(PRODUCTION_ROOT).parts
            for token in _PATH_TOKEN.findall(Path(part).stem)
        }
        if forbidden := tokens & FORBIDDEN_IMPLEMENTATION_PATH_PARTS:
            violations.append(f"{relative_path}: {sorted(forbidden)}")

    assert not violations, "deferred implementation modules found:\n" + "\n".join(
        violations
    )


@pytest.mark.parametrize(
    "source",
    [
        'import importlib\nimportlib.import_module("json")',
        'import importlib as loader\nloader.import_module("json")',
        'import importlib.util\nimportlib.import_module("json")',
        'from importlib import import_module\nimport_module("json")',
        'from importlib import import_module as load\nload("json")',
        '__import__("json")',
        'import builtins\nbuiltins.__import__("json")',
        'import builtins as runtime\nruntime.__import__("json")',
        'from builtins import __import__ as load\nload("json")',
        'import importlib\nmodule_name = "json"\nimportlib.import_module(module_name)',
        'module_name = "json"\n__import__(module_name)',
        'import importlib\nload = importlib.import_module\nload("json")',
        (
            "from importlib import import_module\n"
            'module_name = "json"\nload = import_module\nload(module_name)'
        ),
        'module_name = "json"\nload = __import__\nload(module_name)',
        (
            "import builtins\n"
            'module_name = "json"\nload = builtins.__import__\nload(module_name)'
        ),
    ],
    ids=[
        "importlib",
        "importlib-alias",
        "importlib-submodule-binding",
        "from-importlib",
        "from-importlib-alias",
        "builtin",
        "builtins-module",
        "builtins-module-alias",
        "from-builtins-alias",
        "nonliteral-importlib",
        "nonliteral-builtin",
        "assigned-importlib-callable",
        "assigned-from-import-callable",
        "assigned-builtin-callable",
        "assigned-builtins-attribute",
    ],
)
def test_dynamic_imports_are_rejected_fail_closed(source: str) -> None:
    violations = _source_import_violations(source, Path("adversarial.py"))

    assert violations
    assert any("dynamic import" in violation for violation in violations)


@pytest.mark.parametrize(
    "source",
    [
        (
            "import importlib\n"
            'load = getattr(importlib, "import_module")\n'
            'load("urllib.request")'
        ),
        (
            "import importlib.util\n"
            'spec = importlib.util.spec_from_file_location("plugin", "/tmp/plugin.py")\n'
            "assert spec is not None and spec.loader is not None\n"
            "spec.loader.exec_module(object())"
        ),
    ],
    ids=["getattr-import-module", "importlib-util-loader"],
)
def test_dynamic_loader_modules_are_rejected(source: str) -> None:
    violations = _source_import_violations(source, Path("adversarial.py"))

    assert violations
    assert any("forbidden import" in violation for violation in violations)


@pytest.mark.parametrize(
    "source",
    [
        "import requests",
        "import httpx",
        "import httpcore",
        "import aiohttp",
        "import urllib3",
        "import urllib.request",
        "from urllib import request",
        "import http.client",
        "from http import client",
        "import socket",
        "import websocket",
        "import websockets",
        "import subprocess",
    ],
    ids=[
        "requests",
        "httpx",
        "httpcore",
        "aiohttp",
        "urllib3",
        "urllib-request",
        "from-urllib-request",
        "http-client",
        "from-http-client",
        "socket",
        "websocket",
        "websockets",
        "subprocess",
    ],
)
def test_network_and_process_imports_are_rejected(source: str) -> None:
    violations = _source_import_violations(source, Path("adversarial.py"))

    assert violations
    assert all("forbidden import" in violation for violation in violations)


def test_urllib_parse_imports_remain_allowed() -> None:
    source = (
        "import json\n"
        "import urllib.parse\n"
        "from urllib import parse\n"
        "from pydantic import BaseModel\n"
        "from atlasrag.domain.base import FrozenModel"
    )

    assert not _source_import_violations(source, Path("parsing.py"))


def test_ordinary_compile_and_invoke_calls_remain_allowed() -> None:
    source = "builder.compile()\nrunner.invoke()"

    assert not _source_import_violations(source, Path("ordinary_calls.py"))


def test_production_python_manifest_rejects_new_adapter_module(tmp_path: Path) -> None:
    production_root = tmp_path / "atlasrag"
    for relative_path in EXPECTED_PRODUCTION_FILES:
        path = production_root / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('"""Test module."""\n', encoding="utf-8")
    adapter_path = production_root / "adapters" / "search.py"
    adapter_path.parent.mkdir(parents=True)
    adapter_path.write_text('"""Deferred search adapter."""\n', encoding="utf-8")

    violations = _production_manifest_violations(production_root)

    assert violations == ("unexpected production files: ['adapters/search.py']",)


@pytest.mark.parametrize(
    "relative_path",
    [
        "domain/indexing/unapproved.py",
        "services/indexing/unapproved.py",
    ],
)
def test_stage4_manifest_admits_only_explicit_files(
    tmp_path: Path, relative_path: str
) -> None:
    production_root = tmp_path / "atlasrag"
    for allowed_path in EXPECTED_PRODUCTION_FILES:
        path = production_root / allowed_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('"""Test module."""\n', encoding="utf-8")
    unexpected_path = production_root / relative_path
    unexpected_path.parent.mkdir(parents=True, exist_ok=True)
    unexpected_path.write_text('"""Unapproved indexing module."""\n', encoding="utf-8")
    assert _production_manifest_violations(production_root) == (
        f"unexpected production files: ['{relative_path}']",
    )


def _write_stub_initializers(production_root: Path) -> None:
    for package_name in (
        "observability",
        "providers",
        "repositories",
        "runtime",
        "services",
    ):
        initializer = production_root / package_name / "__init__.py"
        initializer.parent.mkdir(parents=True, exist_ok=True)
        initializer.write_text('"""Boundary package."""\n', encoding="utf-8")


@pytest.mark.parametrize(
    ("package_name", "implementation"),
    [
        ("providers", "def provide() -> None:\n    pass"),
        ("repositories", "class Repository:\n    pass"),
        ("services", "configure()"),
        ("observability", "import logging"),
    ],
    ids=["function", "class", "services-call", "import"],
)
def test_stub_initializers_reject_executable_or_imported_content(
    tmp_path: Path,
    package_name: str,
    implementation: str,
) -> None:
    production_root = tmp_path / "atlasrag"
    _write_stub_initializers(production_root)
    initializer = production_root / package_name / "__init__.py"
    initializer.write_text(
        f'"""Boundary package."""\n\n{implementation}\n', encoding="utf-8"
    )

    violations = _stub_package_violations(production_root)

    assert any(f"{package_name}/__init__.py" in item for item in violations)


def test_stub_packages_reject_provider_implementation_module(tmp_path: Path) -> None:
    production_root = tmp_path / "atlasrag"
    _write_stub_initializers(production_root)
    provider_module = production_root / "providers" / "search.py"
    provider_module.write_text("class SearchProvider:\n    pass\n", encoding="utf-8")

    violations = _stub_package_violations(production_root)

    assert any("providers" in item and "search.py" in item for item in violations)


@pytest.mark.parametrize("dependency", ["psycopg", "websocket-client", "httpcore"])
def test_build_system_requires_are_checked_without_lockfile_mutation(
    tmp_path: Path, dependency: str
) -> None:
    source = (REPOSITORY_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    original = 'requires = ["setuptools>=83.0.0,<84.0.0"]'
    replacement = f'requires = ["setuptools>=83.0.0,<84.0.0", "{dependency}>=1.0.0"]'
    assert original in source
    pyproject_path = tmp_path / "pyproject.toml"
    pyproject_path.write_text(source.replace(original, replacement), encoding="utf-8")

    violations = _dependency_manifest_violations(
        pyproject_path, REPOSITORY_ROOT / "uv.lock"
    )

    assert violations == {
        "pyproject.toml": [f"build-system.requires: unexpected {dependency}"]
    }


def test_dependency_manifest_rejects_missing_runtime_dependency(
    tmp_path: Path,
) -> None:
    source = (REPOSITORY_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    original = '"pydantic>=2.12.0,<3.0.0"'
    assert original in source
    pyproject_path = tmp_path / "pyproject.toml"
    pyproject_path.write_text(
        source.replace(original + ",", "").replace(original, ""), encoding="utf-8"
    )

    violations = _dependency_manifest_violations(
        pyproject_path, REPOSITORY_ROOT / "uv.lock"
    )

    assert violations == {"pyproject.toml": ["project.dependencies: missing pydantic"]}


def test_dependency_manifest_rejects_dev_dependency_promoted_to_runtime(
    tmp_path: Path,
) -> None:
    source = (REPOSITORY_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    original = '"pydantic>=2.12.0,<3.0.0"'
    replacement = '"pydantic>=2.12.0,<3.0.0", "pytest>=9.0.3,<10.0.0"'
    assert original in source
    pyproject_path = tmp_path / "pyproject.toml"
    pyproject_path.write_text(source.replace(original, replacement), encoding="utf-8")

    violations = _dependency_manifest_violations(
        pyproject_path, REPOSITORY_ROOT / "uv.lock"
    )

    assert violations == {"pyproject.toml": ["project.dependencies: unexpected pytest"]}


def test_dependency_manifest_rejects_missing_locked_distribution(
    tmp_path: Path,
) -> None:
    lock_path = tmp_path / "uv.lock"
    lock_path.write_text(
        "\n".join(
            f'[[package]]\nname = "{name}"'
            for name in sorted(EXPECTED_LOCKED_DISTRIBUTIONS - {"colorama"})
        ),
        encoding="utf-8",
    )

    violations = _dependency_manifest_violations(
        REPOSITORY_ROOT / "pyproject.toml", lock_path
    )

    assert violations == {"uv.lock": ["missing colorama"]}


def test_dependency_manifest_rejects_unknown_locked_distribution(
    tmp_path: Path,
) -> None:
    lock_path = tmp_path / "uv.lock"
    lock_path.write_text(
        (REPOSITORY_ROOT / "uv.lock").read_text(encoding="utf-8")
        + '\n[[package]]\nname = "unapproved-runtime"\nversion = "1.0.0"\n',
        encoding="utf-8",
    )
    violations = _dependency_manifest_violations(
        REPOSITORY_ROOT / "pyproject.toml", lock_path
    )
    assert violations == {"uv.lock": ["unexpected unapproved-runtime"]}


@pytest.mark.parametrize("dependency", ["langsmith", "unapproved-runtime"])
def test_dependency_manifest_rejects_unapproved_direct_runtime(
    tmp_path: Path, dependency: str
) -> None:
    source = (REPOSITORY_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    pyproject_path = tmp_path / "pyproject.toml"
    pyproject_path.write_text(
        source.replace("dependencies = [", f'dependencies = ["{dependency}",', 1),
        encoding="utf-8",
    )
    violations = _dependency_manifest_violations(
        pyproject_path, REPOSITORY_ROOT / "uv.lock"
    )
    assert violations == {
        "pyproject.toml": [f"project.dependencies: unexpected {dependency}"]
    }
