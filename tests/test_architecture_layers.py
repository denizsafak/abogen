"""AST import-layering tests enforcing single-core dependency boundaries."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Iterable, List, Tuple

ABOGEN_ROOT = Path(__file__).resolve().parent.parent / "abogen"

CORE_PACKAGES = (
    "domain",
    "application",
    "infrastructure",
    "tts_plugin",
    "integrations",
    "epub3",
)

FORBIDDEN_IN_CORE = (
    "PyQt6",
    "flask",
    "fastapi",
    "starlette",
    "webview",
    "abogen.pyqt",
    "abogen.webui",
    "abogen.adapters",
)

FORBIDDEN_IN_DOMAIN = (
    "abogen.application",
    "abogen.infrastructure",
)

ROOT_MODULE_ALLOWLIST = {
    "__init__.py",
    "bootstrap.py",
    "constants.py",
    "offline_mode.py",
    "shutdown.py",
    "utils.py",
}


def _iter_py_files(subdir: str) -> Iterable[Path]:
    target = ABOGEN_ROOT / subdir
    if not target.exists():
        return []
    return sorted(p for p in target.rglob("*.py") if "__pycache__" not in p.parts)


def _extract_imports(path: Path) -> List[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    imports: List[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imports.append(alias.name)
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                imports.append(node.module)
    return imports


def _matches_forbidden(module_name: str, forbidden: Tuple[str, ...]) -> bool:
    return any(
        module_name == prefix or module_name.startswith(f"{prefix}.")
        for prefix in forbidden
    )


def test_core_layers_never_import_ui_or_adapters() -> None:
    violations: List[str] = []
    for pkg in CORE_PACKAGES:
        for py_file in _iter_py_files(pkg):
            for imp in _extract_imports(py_file):
                if _matches_forbidden(imp, FORBIDDEN_IN_CORE):
                    rel = py_file.relative_to(ABOGEN_ROOT.parent)
                    violations.append(f"{rel}: imports {imp}")

    assert not violations, "Core layer UI/adapter import violations:\n" + "\n".join(violations)


def test_root_modules_stay_within_allowlist() -> None:
    actual = {
        path.name
        for path in ABOGEN_ROOT.iterdir()
        if path.is_file() and path.suffix == ".py"
    }
    unexpected = sorted(actual - ROOT_MODULE_ALLOWLIST)
    assert not unexpected, (
        "Unexpected root-level Python modules; place feature modules in a layer "
        f"instead: {unexpected}"
    )


def test_root_modules_never_import_adapters_or_web_frameworks() -> None:
    forbidden = (
        "abogen.adapters",
        "abogen.pyqt",
        "flask",
        "fastapi",
        "starlette",
        "webview",
    )
    violations: List[str] = []
    for path in sorted(ABOGEN_ROOT.glob("*.py")):
        if path.name not in ROOT_MODULE_ALLOWLIST:
            continue
        for imp in _extract_imports(path):
            if _matches_forbidden(imp, forbidden):
                violations.append(f"{path.name}: imports {imp}")
    assert not violations, "Root module boundary violations:\n" + "\n".join(violations)


def test_domain_never_imports_application_or_infrastructure() -> None:
    violations: List[str] = []
    for py_file in _iter_py_files("domain"):
        for imp in _extract_imports(py_file):
            if _matches_forbidden(imp, FORBIDDEN_IN_DOMAIN):
                rel = py_file.relative_to(ABOGEN_ROOT.parent)
                violations.append(f"{rel}: imports {imp}")

    assert not violations, "Domain upward import violations:\n" + "\n".join(violations)


def test_custom_weights_feature_is_removed() -> None:
    """The "Add weights" feature is gone: no module, import, route or symbol."""
    assert not (ABOGEN_ROOT / "domain" / "custom_models.py").exists()

    forbidden_symbols = (
        "abogen.domain.custom_models",
        "custom_models",
        "register_custom",
        "CustomModelCreateRequest",
        "ABOGEN_CUSTOM_MODELS_PATH",
    )
    violations: List[str] = []
    for py_file in sorted(ABOGEN_ROOT.rglob("*.py")):
        if "__pycache__" in py_file.parts:
            continue
        text = py_file.read_text(encoding="utf-8")
        for symbol in forbidden_symbols:
            if symbol in text:
                rel = py_file.relative_to(ABOGEN_ROOT.parent)
                violations.append(f"{rel}: still references {symbol}")

    assert not violations, "Custom weights leftovers:\n" + "\n".join(violations)


def test_builtin_local_engines_are_dynamic_not_shipped_plugin_packages() -> None:
    repo_root = ABOGEN_ROOT.parent
    assert not (repo_root / "plugins").exists()

    violations: List[str] = []
    for pkg in CORE_PACKAGES:
        for py_file in _iter_py_files(pkg):
            for imp in _extract_imports(py_file):
                if imp == "plugins" or imp.startswith("plugins."):
                    rel = py_file.relative_to(repo_root)
                    violations.append(f"{rel}: imports {imp}")
    assert not violations, "Built-in engines must use AudioCppEngineRegistry:\n" + "\n".join(violations)


def test_domain_has_no_network_or_subprocess_imports() -> None:
    forbidden = ("httpx", "urllib.request", "urllib.error", "urllib.urlopen", "requests", "subprocess")
    # Pre-existing domain modules outside the audio.cpp refactor; keep this
    # list strictly frozen so no new domain module introduces I/O imports.
    legacy_allowlist = {
        "abogen/domain/audio_buffer.py": {"subprocess"},
        "abogen/domain/audio_decode.py": {"subprocess"},
        "abogen/domain/audio_sink.py": {"subprocess"},
        "abogen/domain/huggingface_token.py": {"httpx"},
    }
    violations: List[str] = []
    for py_file in _iter_py_files("domain"):
        rel = py_file.relative_to(ABOGEN_ROOT.parent).as_posix()
        allowed = legacy_allowlist.get(rel, set())
        for imp in _extract_imports(py_file):
            if _matches_forbidden(imp, forbidden) and not _matches_forbidden(imp, tuple(allowed)):
                violations.append(f"{rel}: imports {imp}")
    assert not violations, "Domain must not perform network/subprocess I/O:\n" + "\n".join(violations)


def test_retired_engine_shim_modules_stay_deleted() -> None:
    engines_dir = ABOGEN_ROOT / "application" / "engines"
    assert not (engines_dir / "models_catalog.py").exists()
    assert not (engines_dir / "gguf_registry.py").exists()
