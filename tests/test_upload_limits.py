"""Bounded streaming upload-limit tests for cloned voice reference audio."""

from __future__ import annotations

from pathlib import Path
from typing import Any, List

import pytest
from fastapi import HTTPException

from abogen.adapters.http.routers import voices as voices_router


class _FakeUpload:
    """UploadFile stand-in that records bounded read calls and closure."""

    def __init__(self, payload: bytes, filename: str = "reference.wav") -> None:
        self.filename = filename
        self._payload = payload
        self._offset = 0
        self.read_sizes: List[int] = []
        self.bytes_returned = 0
        self.closed = False

    async def read(self, size: int = -1) -> bytes:
        if size is None or size < 0:
            raise AssertionError("endpoint performed an unbounded read")
        self.read_sizes.append(size)
        if self._offset >= len(self._payload):
            return b""
        chunk = self._payload[self._offset : self._offset + size]
        self._offset += len(chunk)
        self.bytes_returned += len(chunk)
        return chunk

    async def close(self) -> None:
        self.closed = True


@pytest.mark.anyio
async def test_read_upload_limited_reads_bounded_chunks_and_closes() -> None:
    payload = b"abcdefghij" * 10
    upload = _FakeUpload(payload)
    result = await voices_router._read_upload_limited(upload)
    assert result == payload
    assert upload.closed is True
    assert upload.read_sizes and all(size <= voices_router.MAX_REFERENCE_AUDIO_BYTES for size in upload.read_sizes)


@pytest.mark.anyio
async def test_read_upload_limited_rejects_oversized_without_reading_it_all() -> None:
    original_limit = voices_router.MAX_REFERENCE_AUDIO_BYTES
    voices_router.MAX_REFERENCE_AUDIO_BYTES = 32
    try:
        upload = _FakeUpload(b"x" * 512)
        with pytest.raises(HTTPException) as excinfo:
            await voices_router._read_upload_limited(upload)
        assert excinfo.value.status_code == 413
        assert upload.closed is True
        assert 0 < upload.bytes_returned <= 33
        assert upload.bytes_returned < 512
        assert upload.read_sizes and max(upload.read_sizes) <= 33
    finally:
        voices_router.MAX_REFERENCE_AUDIO_BYTES = original_limit


@pytest.mark.anyio
@pytest.mark.parametrize(
    "endpoint",
    [
        "analyze_cloned_voice_audio",
        "process_cloned_voice_audio",
        "transcribe_cloned_voice_audio",
        "preview_draft_cloned_voice",
        "create_cloned_voice",
        "replace_cloned_voice_audio_endpoint",
    ],
)
async def test_clone_upload_endpoints_reject_oversized_uploads_early(
    endpoint: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(voices_router, "MAX_REFERENCE_AUDIO_BYTES", 48)
    monkeypatch.setenv("ABOGEN_CLONED_VOICES_DIR", str(tmp_path / "clones"))
    upload = _FakeUpload(b"z" * 4096)
    func = getattr(voices_router, endpoint)
    call_arguments: dict[str, Any] = {"file": upload}
    if endpoint == "process_cloned_voice_audio":
        call_arguments.update(
            {
                "trim_start": 0.0,
                "trim_end": 0.0,
                "trim_silence": False,
                "normalize": False,
                "response_format": "json",
            }
        )
    elif endpoint == "transcribe_cloned_voice_audio":
        call_arguments.update(
            {"trim_start": 0.0, "trim_end": 0.0, "language": None}
        )
    elif endpoint == "preview_draft_cloned_voice":
        call_arguments.update(
            {
                "request": None,
                "text": "Hello.",
                "tts_provider": "kokoro",
                "variant_id": "",
                "language": None,
                "speed": None,
                "transcript": "",
                "instruct": "",
                "trim_start": 0.0,
                "trim_end": 0.0,
                "use_gpu": None,
                "allow_cpu_fallback": False,
            }
        )
    elif endpoint == "create_cloned_voice":
        call_arguments.update(
            {
                "name": "Too Big",
                "transcript": "",
                "trim_start": 0.0,
                "trim_end": 0.0,
                "consent_confirmed": True,
                "engine_id": "",
                "variant_id": "",
                "instruct": "",
            }
        )
    elif endpoint == "replace_cloned_voice_audio_endpoint":
        call_arguments.update(
            {"voice_id": "missing", "trim_start": 0.0, "trim_end": 0.0}
        )
    with pytest.raises(HTTPException) as excinfo:
        await func(**call_arguments)
    assert excinfo.value.status_code == 413
    assert upload.closed is True
    assert upload.bytes_returned <= 49
    assert upload.bytes_returned < 4096
