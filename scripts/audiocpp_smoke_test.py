#!/usr/bin/env python3
"""Optional integration smoke test for the unified audio.cpp runner.

This script is skipped in CI when no real ``audiocpp_server`` binary and GGUF
models are available. Run it manually with:

    .venv/bin/python scripts/audiocpp_smoke_test.py \
        --binary /path/to/audiocpp_server \
        --models-dir /path/to/models \
        --kokoro-model /path/to/kokoro-82m-q8_0.gguf \
        --aligner-model /path/to/qwen3-forced-aligner-0.6b-q8_0.gguf \
        --second-family supertonic \
        --second-model /path/to/supertonic-3-q8_0.gguf

It boots ``audiocpp_server``, synthesizes a short Kokoro clip with a blended
voice, aligns it with ``qwen3_forced_aligner``, writes SRT output, switches to
a second GGUF model, exercises unload/switch, and asserts that shutdown leaves
no process behind.
"""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", default=os.environ.get("ABOGEN_AUDIOCPP_BINARY", ""))
    parser.add_argument("--models-dir", required=True)
    parser.add_argument("--kokoro-model", required=True)
    parser.add_argument("--aligner-model", required=True)
    parser.add_argument("--second-family", default="supertonic")
    parser.add_argument("--second-model", required=True)
    parser.add_argument("--backend", default="cpu")
    parser.add_argument("--text", default="Hello from the unified audio dot c p p runner.")
    return parser.parse_args()


def main() -> int:
    args = _parse_args()
    models_dir = Path(args.models_dir).expanduser()
    kokoro_path = Path(args.kokoro_model).expanduser()
    aligner_path = Path(args.aligner_model).expanduser()
    second_path = Path(args.second_model).expanduser()
    for label, path in (
        ("Kokoro model", kokoro_path),
        ("aligner model", aligner_path),
        ("second model", second_path),
    ):
        if not path.exists():
            print(f"SKIP: {label} not found: {path}")
            return 0

    from abogen.application.engines.audiocpp_manager import AudioCppEngineManager
    from abogen.application.engines.forced_alignment import ForcedAlignmentCoordinator
    from abogen.infrastructure.subtitle_writer import SrtWriter
    from abogen.domain.config_types import SubtitleConfig
    from abogen.domain.enums import SubtitleFormat, SubtitleMode

    settings = {
        "audiocpp_backend": args.backend,
        "audiocpp_binary_path": str(Path(args.binary).expanduser()) if args.binary else "",
        "audiocpp_models_dir": str(models_dir),
        "espeak_data_path": os.environ.get("ESPEAK_DATA_PATH", ""),
    }
    manager = AudioCppEngineManager(
        models_dir=models_dir,
        settings_provider=lambda: dict(settings),
    )
    try:
        status = manager.status("kokoro")
        if not status.installed:
            print(f"SKIP: audio.cpp runtime not installed: {status.reason}")
            return 0
        if not manager.espeak_status().available:
            print(f"SKIP: espeak-ng is unavailable: {manager.espeak_status().reason}")
            return 0

        client, model_id, _path, _spec = manager.prepare_model(
            engine_id="kokoro",
            variant_id="kokoro-82m",
            path=kokoro_path,
        )
        blend = "af_heart(0.7)+af_bella(0.3)"
        result = client.run_task(
            model_id,
            {
                "text": args.text,
                "language": "en-us",
                "voice_id": blend,
            },
        )
        if not result.audio:
            raise RuntimeError("Kokoro synthesis returned no audio")
        print(f"Synthesized Kokoro blend {blend}: {len(result.audio)} bytes")

        coordinator = ForcedAlignmentCoordinator(client=client, manager=manager)
        # Prepare the aligner explicitly using the supplied path by temporarily
        # pointing the manager's registry resolution at the smoke-test file.
        manager.resolve_model_path = (  # type: ignore[method-assign]
            lambda spec, explicit_path=None: (
                aligner_path if spec.is_aligner else kokoro_path
            )
        )
        alignment = coordinator.align(
            result.audio,
            args.text,
            "en-US",
        )
        if not alignment.tokens:
            raise RuntimeError("Forced alignment returned no word tokens")
        print(f"Aligned {len(alignment.tokens)} words with qwen3_forced_aligner")

        with tempfile.TemporaryDirectory() as temp_dir:
            srt_path = Path(temp_dir) / "smoke.srt"
            writer = SrtWriter(
                srt_path,
                SubtitleConfig(format=SubtitleFormat.SRT, mode=SubtitleMode.SENTENCE),
            )
            with writer:
                writer.write_entry(
                    alignment.tokens[0]["start"],
                    alignment.tokens[-1]["end"],
                    args.text,
                )
            assert srt_path.is_file() and srt_path.stat().st_size > 0
            print(f"SRT output verified: {srt_path.stat().st_size} bytes")

        # Switch to a second GGUF model and verify the previous one unloads.
        client.load_model(
            f"smoke-{args.second_family}",
            second_path,
            args.second_family,
            task="tts",
            mode="offline",
        )
        assert client.active_model_id == f"smoke-{args.second_family}"
        unloaded = client.unload_all_models()
        assert not client.active_model_id
        print(f"Switched models and unloaded VRAM: {unloaded}")
        pid = client.pid
        manager.close()
        if pid:
            try:
                os.kill(pid, 0)
            except OSError:
                pass
            else:
                raise RuntimeError(f"audio.cpp server process {pid} is still alive")
        print("Clean shutdown verified: no orphan audiocpp_server process")
        return 0
    finally:
        manager.close()


if __name__ == "__main__":
    raise SystemExit(main())
