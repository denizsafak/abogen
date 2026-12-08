"""Auth token resolution precedence (explicit > env > file > persistent)."""

from pathlib import Path

import pytest

from abogen.adapters.http.auth_token import (
    load_or_create_auth_token,
    read_auth_token_file,
    resolve_auth_token,
    resolve_loopback_auto_login,
)


def test_explicit_token_wins_over_env_and_file(tmp_path: Path) -> None:
    token_file = tmp_path / "tok"
    token_file.write_text("file-token-value-1234567890", encoding="utf-8")
    result = resolve_auth_token(
        explicit_token="explicit-token-1234567890",
        token_file=token_file,
        environ={"ABOGEN_AUTH_TOKEN": "env-token-1234567890"},
    )
    assert result == "explicit-token-1234567890"


def test_env_token_wins_over_file(tmp_path: Path) -> None:
    token_file = tmp_path / "tok"
    token_file.write_text("file-token-value-1234567890\n", encoding="utf-8")
    result = resolve_auth_token(
        token_file=token_file,
        environ={"ABOGEN_AUTH_TOKEN": "env-token-1234567890"},
    )
    assert result == "env-token-1234567890"


def test_token_file_argument_and_env_file(tmp_path: Path) -> None:
    token_file = tmp_path / "tok"
    token_file.write_text("  file-token-value-1234567890\n", encoding="utf-8")
    assert (
        resolve_auth_token(token_file=token_file, environ={})
        == "file-token-value-1234567890"
    )
    assert (
        resolve_auth_token(environ={"ABOGEN_AUTH_TOKEN_FILE": str(token_file)})
        == "file-token-value-1234567890"
    )


def test_missing_or_empty_token_file_is_a_hard_error(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="Could not read"):
        resolve_auth_token(token_file=tmp_path / "missing", environ={})

    empty = tmp_path / "empty"
    empty.write_text("  \n", encoding="utf-8")
    with pytest.raises(ValueError, match="is empty"):
        resolve_auth_token(token_file=empty, environ={})


def test_disable_auth_and_no_config_means_no_token() -> None:
    assert resolve_auth_token(disable_auth=True, environ={"ABOGEN_AUTH_TOKEN": "x" * 20}) is None
    assert resolve_auth_token(environ={}) is None
    assert resolve_auth_token(explicit_token="   ", environ={}) is None


def test_random_generated_token_reuses_settings_file(tmp_path: Path) -> None:
    first = resolve_auth_token(
        settings_dir=tmp_path, generate_random_token=True, environ={}
    )
    assert first and len(first) >= 32
    assert (tmp_path / "auth_token").exists()
    second = resolve_auth_token(
        settings_dir=tmp_path, generate_random_token=True, environ={}
    )
    assert second == first
    # The desktop launcher's historical entry point keeps working.
    assert load_or_create_auth_token(tmp_path) == first


def test_loopback_auto_login_resolution() -> None:
    assert resolve_loopback_auto_login(None, environ={}) is True
    assert resolve_loopback_auto_login(False, environ={}) is False
    assert resolve_loopback_auto_login(True, environ={"ABOGEN_LOOPBACK_AUTO_LOGIN": "0"}) is True
    for raw, expected in [
        ("0", False),
        ("false", False),
        ("no", False),
        ("off", False),
        ("1", True),
        ("true", True),
        ("yes", True),
        ("on", True),
    ]:
        assert resolve_loopback_auto_login(None, environ={"ABOGEN_LOOPBACK_AUTO_LOGIN": raw}) is expected
    with pytest.raises(ValueError, match="Invalid ABOGEN_LOOPBACK_AUTO_LOGIN"):
        resolve_loopback_auto_login(None, environ={"ABOGEN_LOOPBACK_AUTO_LOGIN": "maybe"})


def test_read_auth_token_file_strips_whitespace(tmp_path: Path) -> None:
    token_file = tmp_path / "tok"
    token_file.write_text("abc123\n", encoding="utf-8")
    assert read_auth_token_file(token_file) == "abc123"
