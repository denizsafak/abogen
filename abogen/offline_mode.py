"""Runtime helpers for Strict Offline Mode.

The ``disable_kokoro_internet`` setting is applied to Hugging Face during
process startup (``HF_HUB_OFFLINE``). spaCy and FFmpeg downloads are not
controlled by Hugging Face, so they check this helper directly.
"""

from __future__ import annotations

import os


def is_offline_mode() -> bool:
    """Return True when the user has enabled Strict Offline Mode.

    Reads the live config each time so a freshly saved setting is respected
    even before the process restarts. The Hugging Face flag is also honoured
    when it was set externally.
    """
    if os.environ.get("HF_HUB_OFFLINE") == "1":
        return True
    if os.environ.get("TRANSFORMERS_OFFLINE") == "1":
        return True
    try:
        from abogen.utils import load_config

        cfg = load_config() or {}
    except Exception:
        return False
    return bool(cfg.get("disable_kokoro_internet", False))


def block_spacy_downloads() -> None:
    """Make ``spacy.cli.download`` fail fast when offline.

    Third-party code (notably misaki's English G2P) calls
    ``spacy.cli.download`` directly, bypassing Abogen's own spaCy helper.
    Replacing the function keeps those paths from reaching the network.
    """
    try:
        import spacy.cli as spacy_cli
    except Exception:
        return

    current = getattr(spacy_cli, "download", None)
    if current is None or getattr(current, "_abogen_offline_guard", False):
        return

    def offline_download(*_args, **_kwargs):
        raise RuntimeError(
            "Strict Offline Mode is enabled, so Abogen cannot download spaCy "
            "models. Disable Strict Offline Mode once to download the model, "
            "or install it manually with 'python -m spacy download <model>'."
        )

    offline_download._abogen_offline_guard = True  # type: ignore[attr-defined]
    spacy_cli.download = offline_download  # type: ignore[assignment]


__all__ = ["is_offline_mode", "block_spacy_downloads"]
