"""Shared storage primitives: atomic JSON, path containment, settings dir."""

from __future__ import annotations

import json
import os
import stat
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from abogen.domain import path_utils
from abogen.domain.path_utils import (
    cleanup_temp_files,
    dedupe_paths,
    is_path_within,
    path_relative_to,
    same_path,
)
from abogen.infrastructure.json_store import read_json, write_json


def _tmp_entries(directory: Path) -> list[str]:
    return [p.name for p in directory.iterdir() if p.name.endswith(".tmp")]


# ---------------------------------------------------------------------------
# Atomic JSON persistence
# ---------------------------------------------------------------------------


def test_write_json_creates_parent_private_and_compact(tmp_path: Path) -> None:
    target = tmp_path / "nested" / "data.json"
    write_json(
        target,
        {"value": "caf\u00e9", "items": [1, 2]},
        ensure_ascii=False,
        separators=(",", ":"),
        fsync=True,
    )
    assert target.read_text(encoding="utf-8") == '{"value":"caf\u00e9","items":[1,2]}'
    assert read_json(target) == {"value": "caf\u00e9", "items": [1, 2]}
    if os.name != "nt":
        assert stat.S_IMODE(target.stat().st_mode) == 0o600
    assert _tmp_entries(target.parent) == []


def test_write_json_cleans_temp_and_keeps_original_on_replace_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "data.json"
    write_json(target, {"version": 1})
    original = target.read_text(encoding="utf-8")

    real_replace = path_utils.os.replace

    def failing_replace(src, dst):
        raise OSError("replace failed")

    monkeypatch.setattr(path_utils.os, "replace", failing_replace)
    with pytest.raises(OSError):
        write_json(target, {"version": 2})
    monkeypatch.setattr(path_utils.os, "replace", real_replace)

    assert target.read_text(encoding="utf-8") == original
    assert _tmp_entries(tmp_path) == []


def test_write_json_preserves_mode_only_when_requested(tmp_path: Path) -> None:
    if os.name == "nt":
        pytest.skip("POSIX mode bits")
    target = tmp_path / "data.json"
    write_json(target, {"a": 1})
    assert stat.S_IMODE(target.stat().st_mode) == 0o600

    os.chmod(target, 0o640)
    write_json(target, {"a": 2})
    assert stat.S_IMODE(target.stat().st_mode) == 0o600

    os.chmod(target, 0o640)
    write_json(target, {"a": 3}, preserve_mode=True)
    assert stat.S_IMODE(target.stat().st_mode) == 0o640


def test_read_json_strict_and_default(tmp_path: Path) -> None:
    missing = tmp_path / "missing.json"
    with pytest.raises(FileNotFoundError):
        read_json(missing)
    assert read_json(missing, default={"fallback": True}) == {"fallback": True}

    broken = tmp_path / "broken.json"
    broken.write_text("{not json", encoding="utf-8")
    with pytest.raises(ValueError):
        read_json(broken)
    assert read_json(broken, default=None) is None


def test_concurrent_atomic_writes_use_unique_temp_names(tmp_path: Path) -> None:
    target = tmp_path / "shared.json"
    errors: list[BaseException] = []
    barrier = threading.Barrier(6)

    def worker(index: int) -> None:
        try:
            barrier.wait(timeout=5)
            for iteration in range(30):
                write_json(target, {"writer": index, "iteration": iteration})
                payload = read_json(target)
                assert isinstance(payload, dict)
        except BaseException as exc:  # noqa: BLE001 - surfaced through assertion
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=15)
    assert not errors
    assert _tmp_entries(tmp_path) == []
    assert isinstance(read_json(target), dict)


def test_cleanup_temp_files_removes_legacy_and_unique_leftovers(tmp_path: Path) -> None:
    target = tmp_path / "state.json"
    target.write_text("{}", encoding="utf-8")
    legacy = tmp_path / ".state.json.tmp"
    unique = tmp_path / ".state.json.abc123.tmp"
    other = tmp_path / ".other.json.tmp"
    for path in (legacy, unique, other):
        path.write_text("partial", encoding="utf-8")
    cleanup_temp_files(target)
    assert not legacy.exists()
    assert not unique.exists()
    assert other.exists()
    assert target.exists()


# ---------------------------------------------------------------------------
# Path containment and same-path helpers
# ---------------------------------------------------------------------------


def test_containment_and_same_path_resolve_symlinks(tmp_path: Path) -> None:
    root = tmp_path / "root"
    book = root / "book"
    book.mkdir(parents=True)
    audio = book / "story.wav"
    audio.write_bytes(b"RIFF")
    link = tmp_path / "link-to-book"
    try:
        link.symlink_to(book, target_is_directory=True)
    except OSError:
        pytest.skip("symlinks unavailable on this platform")

    assert same_path(link, book)
    assert same_path(link / "story.wav", audio)
    assert is_path_within(audio, root)
    assert is_path_within(root, root)
    assert path_relative_to(audio, root) == Path("book") / "story.wav"
    assert path_relative_to(root, root) == Path(".")
    assert not is_path_within(tmp_path / "root2", root)
    assert path_relative_to(tmp_path / "root2", root) is None

    outside = tmp_path / "outside"
    outside.mkdir()
    escape = root / "escape"
    escape.symlink_to(outside, target_is_directory=True)
    assert not is_path_within(escape / "secret.txt", root)
    assert path_relative_to(escape / "secret.txt", root) is None


def test_containment_handles_windows_case_insensitivity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    original_normcase = os.path.normcase
    monkeypatch.setattr(
        path_utils.os.path,
        "normcase",
        lambda value: original_normcase(str(value)).lower(),
    )
    mixed = tmp_path / "Case" / "Book"
    lowered = tmp_path / "case" / "book"
    assert same_path(mixed, lowered)
    assert is_path_within(mixed / "audio" / "a.wav", lowered)
    assert path_relative_to(mixed / "audio" / "a.wav", lowered) == Path("audio") / "a.wav"


def test_dedupe_paths_collapses_symlink_duplicates(tmp_path: Path) -> None:
    root = tmp_path / "root"
    root.mkdir()
    file_path = root / "file.txt"
    file_path.write_text("x", encoding="utf-8")
    alias = tmp_path / "alias"
    try:
        alias.symlink_to(root, target_is_directory=True)
    except OSError:
        pytest.skip("symlinks unavailable on this platform")
    assert dedupe_paths([root, alias, file_path, root / "."]) == [root, file_path]


def test_sidecar_resolution_rejects_symlink_escape(tmp_path: Path) -> None:
    from abogen.application.book_sidecar import _resolve_sibling

    book_dir = tmp_path / "book"
    book_dir.mkdir()
    outside = tmp_path / "secret.txt"
    outside.write_text("secret", encoding="utf-8")
    link = book_dir / "cover.jpg"
    try:
        link.symlink_to(outside)
    except OSError:
        pytest.skip("symlinks unavailable on this platform")
    assert _resolve_sibling("cover.jpg", book_dir) is None


# ---------------------------------------------------------------------------
# Settings directory single source and cache behavior
# ---------------------------------------------------------------------------


def test_settings_directory_shared_resolver_and_utils_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from abogen import utils
    from abogen.domain import model_paths

    first = tmp_path / "first-settings"
    second = tmp_path / "second-settings"
    monkeypatch.setenv("ABOGEN_SETTINGS_DIR", str(first))
    monkeypatch.delenv("ABOGEN_DATA", raising=False)
    monkeypatch.delenv("ABOGEN_DATA_DIR", raising=False)
    utils.get_user_settings_dir.cache_clear()
    try:
        assert path_utils.resolve_settings_dir() == first.resolve()
        assert model_paths.resolve_settings_dir() == first.resolve()
        assert Path(utils.get_user_settings_dir()) == first.resolve()
        assert first.is_dir()

        monkeypatch.setenv("ABOGEN_SETTINGS_DIR", str(second))
        assert model_paths.resolve_settings_dir() == second.resolve()
        assert Path(utils.get_user_settings_dir()) == first.resolve()
        utils.get_user_settings_dir.cache_clear()
        assert Path(utils.get_user_settings_dir()) == second.resolve()
        assert second.is_dir()
    finally:
        utils.get_user_settings_dir.cache_clear()


# ---------------------------------------------------------------------------
# Remote scope aliasing
# ---------------------------------------------------------------------------


def test_remote_root_aliases_and_library_public_paths_preserved(tmp_path: Path) -> None:
    from abogen.adapters.http.routers.library import _public_library_path
    from abogen.adapters.http.routers.system import (
        _decode_public_path,
        _encode_public_path,
        _root_aliases,
    )

    uploads = tmp_path / "uploads"
    outputs = tmp_path / "outputs"
    uploads.mkdir()
    outputs.mkdir()
    runtime = SimpleNamespace(fs_roots=[uploads, outputs], local_machine=False)

    aliases = _root_aliases(runtime)
    assert [alias for alias, _root in aliases] == ["uploads", "outputs"]
    assert _encode_public_path(outputs, runtime) == "outputs"
    assert _encode_public_path(outputs / "books" / "a.wav", runtime) == "outputs/books/a.wav"
    assert _decode_public_path("outputs/books/a.wav", runtime) == (
        outputs / "books" / "a.wav"
    ).resolve()
    assert _public_library_path(outputs / "books" / "a.wav", runtime) == "books/a.wav"

    duplicate_a = tmp_path / "a" / "media"
    duplicate_b = tmp_path / "b" / "media"
    duplicate_a.mkdir(parents=True)
    duplicate_b.mkdir(parents=True)
    duplicate_runtime = SimpleNamespace(
        fs_roots=[duplicate_a, duplicate_b], local_machine=False
    )
    duplicate_aliases = _root_aliases(duplicate_runtime)
    assert [alias for alias, _root in duplicate_aliases] == ["media", "media-2"]
    assert _encode_public_path(duplicate_b / "book.wav", duplicate_runtime) == (
        "media-2/book.wav"
    )
