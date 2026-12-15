"""Guards for shared HTTP router runtime access and cache headers."""

from __future__ import annotations

import ast
import importlib
from pathlib import Path
from types import SimpleNamespace

import pytest

from abogen.adapters.http import deps

ROUTERS_DIR = (
    Path(__file__).resolve().parents[1]
    / "abogen"
    / "adapters"
    / "http"
    / "routers"
)

EXPECTED_HEADER_HELPERS = {
    "drafts.py": {"no_store_headers"},
    "jobs.py": {"no_store_headers", "private_cache_headers"},
    "library.py": {"private_cache_headers"},
    "listen_only.py": {"no_store_headers"},
    "settings.py": {"no_store_headers"},
    "voices.py": {"no_store_headers", "private_cache_headers"},
}


def _router_paths() -> list[Path]:
    return sorted(
        path
        for path in ROUTERS_DIR.glob("*.py")
        if path.name != "__init__.py"
    )


def _imported_deps_helpers(tree: ast.Module) -> set[str]:
    helpers: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == "abogen.adapters.http.deps":
            helpers.update(alias.name for alias in node.names)
    return helpers


def test_get_runtime_reads_app_state_runtime() -> None:
    sentinel = object()
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(runtime=sentinel)))
    assert deps.get_runtime(request) is sentinel


def test_get_runtime_preserves_missing_state_error() -> None:
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace()))
    with pytest.raises(AttributeError):
        deps.get_runtime(request)


def test_cache_header_helpers_return_expected_fresh_dicts() -> None:
    assert deps.no_store_headers() == {"Cache-Control": "no-store"}
    assert deps.private_cache_headers() == {"Cache-Control": "private, no-store"}

    first = deps.no_store_headers()
    first["X-Test"] = "mutated"
    assert deps.no_store_headers() == {"Cache-Control": "no-store"}

    second = deps.private_cache_headers()
    second["X-Test"] = "mutated"
    assert deps.private_cache_headers() == {"Cache-Control": "private, no-store"}


def test_every_router_uses_shared_runtime_dependency() -> None:
    router_paths = _router_paths()
    assert router_paths

    for path in router_paths:
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source)
        helpers = _imported_deps_helpers(tree)
        assert "get_runtime" in helpers, f"{path.name} must import get_runtime from deps"
        assert "request.app.state.runtime" not in source, (
            f"{path.name} must not define a local runtime accessor"
        )
        function_names = {
            node.name
            for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        }
        assert "_get_runtime" not in function_names
        assert "_runtime" not in function_names

        module = importlib.import_module(
            f"abogen.adapters.http.routers.{path.stem}"
        )
        assert module.get_runtime is deps.get_runtime


def test_routers_use_shared_cache_header_helpers() -> None:
    for path in _router_paths():
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source)
        helpers = _imported_deps_helpers(tree)
        expected = EXPECTED_HEADER_HELPERS.get(path.name, set())
        assert expected <= helpers, f"{path.name} must import {sorted(expected)}"
        assert "Cache-Control" not in source, (
            f"{path.name} must use the shared cache header helper"
        )
        assert "_PRIVATE_CACHE_HEADERS" not in source
