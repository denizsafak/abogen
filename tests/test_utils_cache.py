import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


@pytest.fixture(autouse=True)
def clear_utils_cache():
    import abogen.utils as utils

    getattr(utils.get_user_cache_root, "cache_clear")()
    yield
    getattr(utils.get_user_cache_root, "cache_clear")()


def test_abogen_temp_dir_configures_cache_root(monkeypatch, tmp_path):
    import abogen.utils as utils

    cache_root = tmp_path / "cache-root"
    home_dir = tmp_path / "home"

    monkeypatch.setenv("ABOGEN_TEMP_DIR", str(cache_root))
    monkeypatch.setenv("HOME", str(home_dir))
    for key in ("XDG_CACHE_HOME", "ABOGEN_INTERNAL_CACHE_ROOT"):
        monkeypatch.delenv(key, raising=False)

    root = utils.get_user_cache_root()

    assert root == os.path.abspath(str(cache_root))
    assert os.environ["XDG_CACHE_HOME"] == root


def test_get_huggingface_home_is_removed() -> None:
    import abogen.utils as utils

    assert not hasattr(utils, "get_huggingface_home")
