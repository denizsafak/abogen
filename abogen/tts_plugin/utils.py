"""TTS Plugin Architecture - direct utility functions.

Provides helpers that replace the former compatibility adapter by
calling the Plugin Manager directly.
"""

from __future__ import annotations

import inspect
import io
import wave
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, Iterator, Mapping, NoReturn, Optional

import numpy as np

from abogen.domain.enums import Language
from abogen.tts_plugin.capabilities import BatchSynthesizer
from abogen.tts_plugin.errors import ModelLoadError, ModelNotFoundError
from abogen.tts_plugin.plugin_manager import get_plugin_manager
from abogen.tts_plugin.types import (
    AudioFormat,
    AudioSegment,
    ParameterValues,
    SynthesisRequest,
    VoiceSelection,
)


def to_float32_audio(samples: Any) -> np.ndarray:
    """Convert tensors, arrays and integer PCM to float32 samples."""
    tensor = samples
    if hasattr(tensor, "detach"):
        tensor = tensor.detach()
    if hasattr(tensor, "cpu"):
        try:
            tensor = tensor.cpu()
        except Exception:
            pass
    if hasattr(tensor, "numpy"):
        try:
            tensor = tensor.numpy()
        except Exception:
            pass
    array = np.asarray(tensor)
    if np.issubdtype(array.dtype, np.integer):
        info = np.iinfo(array.dtype)
        scale = float(max(abs(int(info.min)), int(info.max))) or 32768.0
        return array.astype(np.float32) / scale
    return array.astype(np.float32, copy=False)


def coerce_mono_audio(
    samples: Any,
    *,
    channel_axis: Optional[int] = None,
) -> np.ndarray:
    """Flatten samples to one contiguous mono float32 array.

    With ``channel_axis`` set, multi-dimensional input is averaged along that
    axis. With ``channel_axis=None``, both ``(channels, samples)`` and
    ``(samples, channels)`` layouts are accepted: the shorter axis of a 2-D
    input is treated as the channel axis, and extra leading/trailing axes are
    reduced first.
    """
    array = to_float32_audio(samples)
    if channel_axis is not None:
        if array.ndim > 1:
            array = array.mean(axis=channel_axis)
        return np.ascontiguousarray(array, dtype=np.float32).reshape(-1)
    while array.ndim > 2:
        if array.shape[0] == 1:
            array = array[0]
        elif array.shape[-1] == 1:
            array = array[..., 0]
        else:
            array = array.reshape(array.shape[-2], array.shape[-1])
    if array.ndim == 2:
        rows, columns = array.shape
        if rows <= columns:
            array = array.mean(axis=0)
        else:
            array = array.mean(axis=1)
    return np.ascontiguousarray(array, dtype=np.float32).reshape(-1)


def _wav_width_error(
    width: int,
    unsupported_width_error: Optional[Callable[[int], Exception]],
) -> Exception:
    if unsupported_width_error is not None:
        return unsupported_width_error(width)
    return ValueError(f"Unsupported WAV sample width: {width} bytes")


def _decode_wav_with_stdlib(
    source: Any,
    *,
    is_bytes: bool,
    allow_24bit: bool,
    unsupported_width_error: Optional[Callable[[int], Exception]],
) -> tuple[np.ndarray, int, int]:
    opener = io.BytesIO(source) if is_bytes else str(source)
    with wave.open(opener, "rb") as handle:
        channels = max(1, int(handle.getnchannels()))
        width = int(handle.getsampwidth())
        sample_rate = int(handle.getframerate())
        frames = handle.readframes(handle.getnframes())
    if width == 1:
        array = (
            np.frombuffer(frames, dtype=np.uint8).astype(np.float32) - 128.0
        ) / 128.0
    elif width == 2:
        array = np.frombuffer(frames, dtype="<i2").astype(np.float32) / 32768.0
    elif width == 3:
        if not allow_24bit:
            raise _wav_width_error(width, unsupported_width_error)
        raw = np.frombuffer(frames, dtype=np.uint8).reshape(-1, 3).astype(np.int32)
        packed = raw[:, 0] | (raw[:, 1] << 8) | (raw[:, 2] << 16)
        packed = np.where(packed & 0x800000, packed - 0x1000000, packed)
        array = packed.astype(np.float32) / 8388608.0
    elif width == 4:
        array = np.frombuffer(frames, dtype="<i4").astype(np.float32) / 2147483648.0
    else:
        raise _wav_width_error(width, unsupported_width_error)
    return np.asarray(array, dtype=np.float32), sample_rate, channels


def _wav_sample_rate(sample_rate: Any, default_sample_rate: Optional[int]) -> int:
    if default_sample_rate is not None:
        return int(sample_rate or default_sample_rate)
    return int(sample_rate)


def _decode_wav_source(
    source: Any,
    *,
    is_bytes: bool,
    default_sample_rate: Optional[int],
    always_2d: bool,
    channel_axis: Optional[int],
    stdlib_fallback: bool,
    allow_24bit: bool,
    use_soundfile: bool,
    strict_channel_frames: bool,
    unsupported_width_error: Optional[Callable[[int], Exception]],
) -> tuple[np.ndarray, int]:
    if use_soundfile:
        try:
            import soundfile as sf

            if is_bytes:
                data, sample_rate = sf.read(
                    io.BytesIO(source),
                    dtype="float32",
                    always_2d=always_2d,
                )
            else:
                data, sample_rate = sf.read(
                    str(source),
                    dtype="float32",
                    always_2d=always_2d,
                )
        except ImportError:
            if not stdlib_fallback:
                raise
        else:
            return (
                coerce_mono_audio(data, channel_axis=channel_axis),
                _wav_sample_rate(sample_rate, default_sample_rate),
            )

    raw, sample_rate, channels = _decode_wav_with_stdlib(
        source,
        is_bytes=is_bytes,
        allow_24bit=allow_24bit,
        unsupported_width_error=unsupported_width_error,
    )
    if channels > 1 and (
        strict_channel_frames or raw.size % channels == 0
    ):
        raw = raw.reshape(-1, channels)
    return (
        coerce_mono_audio(raw, channel_axis=channel_axis),
        _wav_sample_rate(sample_rate, default_sample_rate),
    )


def decode_wav_bytes(
    data: bytes,
    *,
    default_sample_rate: Optional[int] = None,
    always_2d: bool = False,
    channel_axis: Optional[int] = 1,
    stdlib_fallback: bool = True,
    allow_24bit: bool = True,
    use_soundfile: bool = True,
    strict_channel_frames: bool = False,
    unsupported_width_error: Optional[Callable[[int], Exception]] = None,
) -> tuple[np.ndarray, int]:
    """Decode WAV bytes into mono float32 samples and their sample rate.

    Uses soundfile when available and can fall back to the standard-library
    ``wave`` decoder. ``channel_axis=1`` treats the last dimension as channels;
    ``channel_axis=None`` uses the shorter-axis channel heuristic.
    """
    return _decode_wav_source(
        data,
        is_bytes=True,
        default_sample_rate=default_sample_rate,
        always_2d=always_2d,
        channel_axis=channel_axis,
        stdlib_fallback=stdlib_fallback,
        allow_24bit=allow_24bit,
        use_soundfile=use_soundfile,
        strict_channel_frames=strict_channel_frames,
        unsupported_width_error=unsupported_width_error,
    )


def decode_wav_file(
    path: Any,
    *,
    default_sample_rate: Optional[int] = None,
    always_2d: bool = False,
    channel_axis: Optional[int] = 1,
    stdlib_fallback: bool = True,
    allow_24bit: bool = True,
    use_soundfile: bool = True,
    strict_channel_frames: bool = False,
    unsupported_width_error: Optional[Callable[[int], Exception]] = None,
) -> tuple[np.ndarray, int]:
    """Decode a WAV file path into mono float32 samples and its sample rate."""
    return _decode_wav_source(
        path,
        is_bytes=False,
        default_sample_rate=default_sample_rate,
        always_2d=always_2d,
        channel_axis=channel_axis,
        stdlib_fallback=stdlib_fallback,
        allow_24bit=allow_24bit,
        use_soundfile=use_soundfile,
        strict_channel_frames=strict_channel_frames,
        unsupported_width_error=unsupported_width_error,
    )


def packages_installed(check: Callable[[str], bool], *module_names: str) -> bool:
    """Return True when every module name in ``module_names`` passes ``check``."""
    return all(check(name) for name in module_names)


def accepts_keyword(
    func: Any,
    name: str,
    *,
    include_var_keyword: bool = True,
    on_error: bool = False,
) -> bool:
    """Return True when ``func`` accepts the keyword argument ``name``.

    ``include_var_keyword`` treats ``**kwargs`` as acceptance. ``on_error``
    is returned when the callable signature cannot be inspected.
    """
    try:
        parameters = inspect.signature(func).parameters
    except (TypeError, ValueError):
        return bool(on_error)
    if name in parameters:
        return True
    if not include_var_keyword:
        return False
    return any(
        item.kind is inspect.Parameter.VAR_KEYWORD for item in parameters.values()
    )


def declares_keyword(func: Any, name: str) -> bool:
    """Return True only when ``func`` declares ``name`` explicitly."""
    return accepts_keyword(func, name, include_var_keyword=False, on_error=False)


def supported_kwargs(func: Any, kwargs: Mapping[str, Any]) -> Dict[str, Any]:
    """Drop keyword arguments a callable does not declare."""
    try:
        parameters = inspect.signature(func).parameters
    except (TypeError, ValueError):
        return dict(kwargs)
    if any(
        item.kind is inspect.Parameter.VAR_KEYWORD for item in parameters.values()
    ):
        return dict(kwargs)
    return {key: value for key, value in kwargs.items() if key in parameters}


def require_runtime_available(available: bool, message: str) -> None:
    """Raise ``ModelNotFoundError`` with ``message`` unless ``available``."""
    if not available:
        raise ModelNotFoundError(message)


def require_weights_or_offline(
    model_path: Any,
    message: str,
    *,
    is_offline: Callable[[], bool],
) -> None:
    """Raise when weights are missing and Strict Offline Mode blocks downloads."""
    if model_path is None and is_offline():
        raise ModelNotFoundError(message)


def existing_local_path(path: Any) -> bool:
    """Return True when ``path`` points to an existing local filesystem entry."""
    if path is None:
        return False
    try:
        return Path(path).expanduser().exists()
    except (TypeError, ValueError, OSError):
        return False


def resolve_configured_model(
    model_path: Any,
    config: Any,
    default_model: str,
) -> str:
    """Pick a local weights directory, configured model name, or default."""
    if model_path is not None:
        return str(model_path)
    for attribute in ("model", "model_id"):
        value = getattr(config, attribute, None)
        if value:
            return str(value).strip()
    if isinstance(config, str) and config.strip():
        return config.strip()
    return default_model


def raise_model_load_error(
    label: str,
    exc: BaseException,
    *,
    target: Any = None,
) -> NoReturn:
    """Raise ``ModelLoadError`` with the shared load-failure message."""
    if target is None:
        message = f"Failed to load {label}: {exc}"
    else:
        message = f"Failed to load {label} '{target}': {exc}"
    raise ModelLoadError(message) from exc


def find_gguf_weight(
    model_path: Any,
    preferences: Iterable[str],
    *,
    label: str,
) -> Path:
    """Return the preferred GGUF weight inside ``model_path`` (file or folder)."""
    path = Path(model_path).expanduser()
    if path.is_file():
        if path.suffix.lower() != ".gguf":
            raise ModelNotFoundError(
                f"{label} expects a .gguf weight file, got: {path.name}"
            )
        return path
    if not path.is_dir():
        raise ModelNotFoundError(
            f"{label} weights were not found: {path}. Install the model from Models."
        )
    candidates = [item for item in path.rglob("*.gguf") if item.is_file()]
    if not candidates:
        raise ModelNotFoundError(
            f"No .gguf weights were found in {path}. Install the model from Models."
        )
    preference_list = tuple(preferences)

    def _rank(item: Path) -> tuple[int, str]:
        name = item.name.lower()
        for index, preferred in enumerate(preference_list):
            if name == preferred:
                return index, name
        return len(preference_list), name

    return sorted(candidates, key=_rank)[0]


def resolve_gguf_model_path(
    model_id: str,
    model_path: Any,
    *,
    default_model: str,
    label: str,
) -> Path:
    """Return a local GGUF file or weights folder for the runtime."""
    if model_path is not None:
        candidate = Path(model_path).expanduser()
        if candidate.exists():
            return candidate
        raise ModelNotFoundError(
            f"{label} weights were not found: {candidate}. Install the model from Models."
        )
    target = (model_id or default_model).partition("::")[0].strip()
    candidate = Path(target).expanduser()
    if candidate.exists():
        return candidate
    raise ModelNotFoundError(
        f"{label} weights are not installed. Install a GGUF variant from "
        "Models before selecting this engine."
    )


def get_voices(plugin_id: str) -> tuple[str, ...]:
    """Return the voice-id tuple for *plugin_id*.

    Uses the official Plugin Architecture: PluginManager → Engine → VoiceLister.
    First checks plugin manifest for static voice catalog.
    """
    import logging
    import tempfile
    from pathlib import Path

    from abogen.tts_plugin.host_context import HostContext
    from abogen.tts_plugin.types import EngineConfig

    manager = get_plugin_manager()
    if not manager.has_plugin(plugin_id):
        return ()

    # Check manifest for static voice catalog
    plugin_info = manager.get_plugin(plugin_id)
    if plugin_info is not None:
        manifest = plugin_info.get("manifest")
        if manifest is not None and manifest.voices is not None:
            return tuple(v.id for v in manifest.voices)

    ctx = HostContext(
        config_dir=Path(tempfile.gettempdir()),
        logger=logging.getLogger(f"abogen.utils.{plugin_id}"),
        http_client=type("_StubHttpClient", (), {
            "get": staticmethod(lambda url, **kw: None),
            "post": staticmethod(lambda url, **kw: None),
        })(),
    )

    try:
        engine = manager.create_engine(
            plugin_id,
            context=ctx,
            model_path=None,
            config=EngineConfig(device="cpu"),
        )
    except Exception:
        return ()

    try:
        from abogen.tts_plugin.capabilities import VoiceLister

        if isinstance(engine, VoiceLister):
            manifests = engine.listVoices("builtin")
            return tuple(v.id for v in manifests)
        return ()
    except Exception:
        return ()
    finally:
        engine.dispose()


def get_default_voice(plugin_id: str, fallback: str = "") -> str:
    """Return the first voice of *plugin_id*, or *fallback*."""
    voices = get_voices(plugin_id)
    return voices[0] if voices else fallback


def is_plugin_registered(plugin_id: str) -> bool:
    """Check whether *plugin_id* is loaded by the Plugin Manager."""
    return get_plugin_manager().has_plugin(plugin_id)


def resolve_voice_to_plugin(spec: str, fallback: str = "kokoro") -> str:
    """Determine which plugin owns the given voice specification.

    Resolution rules:
    1. Empty spec -> fallback
    2. Kokoro formula (contains '*' or '+') -> "kokoro"
    3. Exact voice-id match against loaded plugins -> plugin id
    4. Unknown voice -> fallback
    """
    raw = str(spec or "").strip()
    if not raw:
        return fallback

    if "*" in raw or "+" in raw:
        return "kokoro"

    upper = raw.upper()
    manager = get_plugin_manager()

    for manifest in manager.list_plugins():
        if manifest.voices is not None:
            voice_ids = [v.id.upper() for v in manifest.voices]
            if upper in voice_ids:
                return manifest.id
        for voice_source in manifest.engine.voiceSources:
            if voice_source.type == "list" and isinstance(voice_source.config, dict):
                try:
                    engine = manager.create_engine(manifest.id)
                    try:
                        if hasattr(engine, "listVoices"):
                            voice_manifests = engine.listVoices(voice_source.id)
                            voice_ids = [v.id.upper() for v in voice_manifests]
                            if upper in voice_ids:
                                return manifest.id
                    finally:
                        engine.dispose()
                except Exception:
                    continue

    return fallback


@dataclass
class Token:
    """Word timing, in the shape of Kokoro's own tokens."""

    text: str
    whitespace: str = ""
    start_ts: float = 0.0
    end_ts: float = 0.0


@dataclass
class Segment:
    """One engine segment, as yielded by Pipeline."""

    graphemes: str
    audio: np.ndarray
    tokens: list[Token] = field(default_factory=list)
    sample_rate: int = 24000


def _to_request(
    text: str,
    voice: Any = "default",
    speed: float = 1.0,
    split_pattern: str | None = None,
    **kwargs: Any,
) -> SynthesisRequest:
    params: dict[str, Any] = {"speed": speed}
    if split_pattern is not None:
        params["split_pattern"] = split_pattern
    params.update(kwargs)
    return SynthesisRequest(
        text=text,
        voice=VoiceSelection(source="builtin", key=voice),
        parameters=ParameterValues(values=params),
        format=AudioFormat(mime="audio/wav", extension="wav"),
    )


def _to_segment(seg: AudioSegment) -> Segment:
    return Segment(
        graphemes=seg.graphemes,
        audio=np.frombuffer(seg.audio, dtype=np.float32),
        tokens=[
            Token(text=tok.text, whitespace=tok.whitespace, start_ts=tok.start, end_ts=tok.end)
            for tok in seg.tokens
        ],
        sample_rate=int(getattr(seg, "sample_rate", 24000) or 24000),
    )


class Pipeline:
    """Callable wrapper around Engine / EngineSession.

    Presents the same interface that old callers expect::

        pipeline = create_pipeline("kokoro", language=Language.EN_US, device="cpu")
        for segment in pipeline(text, voice="af_nova", speed=1.0):
            audio = segment.audio
    """

    def __init__(
        self,
        engine: Any,
        *,
        owns_engine: bool = False,
        **engine_kwargs: Any,
    ) -> None:
        self._engine = engine
        self._engine_kwargs = engine_kwargs
        self._owns_engine = bool(owns_engine)
        self._session: Any = None

    def _ensure_session(self) -> Any:
        if self._session is None:
            self._session = self._engine.createSession()
        return self._session

    def __call__(
        self,
        text: str,
        voice: str = "default",
        speed: float = 1.0,
        split_pattern: str | None = None,
        **kwargs: Any,
    ) -> Iterator[Segment]:
        call = dict(text=text, voice=voice, speed=speed, split_pattern=split_pattern, **kwargs)
        for _, segment in self.stream_batch([call]):
            yield segment

    def stream_batch(self, calls: Iterable[Mapping[str, Any]]) -> Iterator[tuple[int, Segment]]:
        """Synthesize several calls, letting the engine batch them if it can.

        Args:
            calls: Keyword arguments for ``__call__``, one mapping per call.
                Consumed lazily, so it may be a generator.

        Yields:
            (call index, segment) pairs in order.
        """
        session = self._ensure_session()
        if isinstance(session, BatchSynthesizer):
            for index, seg in session.synthesizeBatch(_to_request(**call) for call in calls):
                yield index, _to_segment(seg)
            return

        for index, call in enumerate(calls):
            result = session.synthesize(_to_request(**call))
            if result.segments:
                for seg in result.segments:
                    yield index, _to_segment(seg)
            else:
                audio = np.frombuffer(result.data, dtype=np.float32)
                yield index, Segment(graphemes=call["text"], audio=audio)

    def resolve_voice(self, voice_spec: str, use_gpu: bool = False) -> Any:
        """Resolve a voice spec for this engine.

        An engine that owns the resolution (a worker engine resolves inside
        its own process) is asked first. Otherwise a formula is loaded from
        the engine's own pipeline when it exposes ``load_single_voice``, and
        everything else is returned unchanged so the engine receives a plain
        catalog name.

        Args:
            voice_spec: Voice name, ``*`` formula, or an already-resolved key.
            use_gpu: Whether formula loading may use the GPU.

        Returns:
            A voice tensor for formulas resolved in this process, or the
            original spec when resolution is delegated or unnecessary.
        """
        if not isinstance(voice_spec, str):
            return voice_spec
        engine_pipeline = getattr(self._engine, "_pipeline", None)
        engine_resolver = getattr(self._engine, "resolve_voice", None)
        if callable(engine_resolver) and not engine_pipeline:
            return engine_resolver(voice_spec)
        if engine_pipeline is not None and hasattr(engine_pipeline, "load_single_voice"):
            if "*" in voice_spec:
                from abogen.domain.voice_formulas import get_new_voice

                return get_new_voice(engine_pipeline, voice_spec, use_gpu)
            return voice_spec
        return voice_spec

    def dispose(self) -> None:
        if self._session is not None:
            try:
                self._session.dispose()
            except Exception:
                pass
            self._session = None
        if self._owns_engine and self._engine is not None:
            engine = self._engine
            self._engine = None
            dispose = getattr(engine, "dispose", None)
            if callable(dispose):
                try:
                    dispose()
                except Exception:
                    pass

    def __del__(self) -> None:
        self.dispose()


def create_pipeline(
    plugin_id: str,
    *,
    language: Language = Language.EN_US,
    device: str = "cpu",
    model: str | None = None,
) -> Pipeline:
    """Create a callable TTS pipeline via the Plugin Architecture.

    Builds a proper HostContext and EngineConfig, then delegates to the
    PluginManager to create the engine. Returns a :class:`Pipeline` whose
    ``__call__`` interface matches the callable protocol used by consumers.

    Args:
        plugin_id: Plugin identifier (e.g., "kokoro", "supertonic").
        language: Language enum value (app-layer type, not engine-specific).
        device: Device to use (e.g., "cpu", "cuda:0").
        model: Optional model identifier for multi-model providers.

    Returns:
        A callable Pipeline instance.
    """
    import logging
    import tempfile
    from pathlib import Path

    from abogen.tts_plugin.host_context import HostContext
    from abogen.tts_plugin.types import EngineConfig

    manager = get_plugin_manager()

    # Prefer the isolated runtime whenever one is installed. The worker
    # imports engine packages itself; this process stays free of them. A native
    # runtime has no Python interpreter, so its plugin runs in this process.
    try:
        from abogen.domain.engine_manifest import get_engine
        from abogen.application.engines.runtime_manager import get_runtime_manager

        manifest = get_engine(plugin_id)
        native_runtime = (
            str(getattr(manifest.runtime, "native_runtime", "") or "").strip()
            if manifest is not None
            else ""
        )
        if (
            manifest is not None
            and not native_runtime
            and get_runtime_manager().status(plugin_id).installed
        ):
            from abogen.tts_plugin.worker_client import WorkerEngine

            return Pipeline(
                WorkerEngine(
                    plugin_id,
                    device=device,
                    default_language=language.value if hasattr(language, "value") else str(language),
                ),
                owns_engine=True,
            )
    except Exception as exc:
        # A broken runtime should surface on first use with a repair action,
        # not silently fall back to importing packages in the main process.
        from abogen.tts_plugin.errors import ModelLoadError

        if isinstance(exc, ModelLoadError):
            raise
        logging.getLogger("abogen.pipeline").debug(
            "Isolated runtime unavailable for %s: %s", plugin_id, exc
        )

    effective_model_id = (model or "").strip()
    if not effective_model_id:
        try:
            from abogen.domain.settings_core import load_settings

            saved_models = load_settings().get("engine_models") or {}
            if isinstance(saved_models, dict):
                effective_model_id = str(saved_models.get(plugin_id) or "").strip()
        except Exception:
            effective_model_id = ""

    from abogen.domain.engine_manifest import get_engine

    manifest_engine = get_engine(plugin_id)
    from abogen.application.engines.selection import validate_model_selector

    effective_model_id = validate_model_selector(plugin_id, effective_model_id)

    from abogen.application.model_manager import resolve_model_target

    if manifest_engine is not None:
        resolved_model, resolved_path = resolve_model_target(
            plugin_id, effective_model_id or None
        )
    else:
        # API providers and user plugins receive a model identifier, never a
        # host filesystem path.
        resolved_model = effective_model_id or None
        resolved_path = None
    variant_id = ""
    # Manifest engines must only receive a verified local path. This is the
    # guard that stops from_pretrained() from downloading weights at load time.
    try:
        from abogen.application.engines.selection import (
            ensure_local_weights,
            preferred_variant_for_engine,
        )
        from abogen.domain.engine_manifest import (
            CAPABILITY_PRESET_VOICES,
            get_variant,
        )

        local = ensure_local_weights(plugin_id, effective_model_id or "")
        if local:
            resolved_model = local
            resolved_path = Path(local)
        engine = manifest_engine
        if engine is not None:
            if resolved_path is None or not Path(resolved_path).expanduser().exists():
                from abogen.tts_plugin.errors import ModelNotFoundError

                raise ModelNotFoundError(
                    f"{engine.name} weights are not installed. Install them from Models. "
                    "Abogen never downloads weights while loading."
                )
            pair = get_variant(effective_model_id) if effective_model_id else None
            if pair is not None and pair[0].id == plugin_id:
                variant_id = pair[1].id
            else:
                from abogen.application.engines.model_store import get_model_store

                record = (
                    get_model_store().get_record(effective_model_id)
                    if effective_model_id
                    else None
                )
                if record is not None and record.engine_id == plugin_id:
                    variant_id = record.variant_id
                else:
                    variant_id = (
                        preferred_variant_for_engine(
                            plugin_id, CAPABILITY_PRESET_VOICES
                        )
                        or ""
                    )
    except Exception:
        # Engines with no manifest (API providers, user plugins) keep the old
        # resolution. Manifest engines re-raise the structured install error.
        if manifest_engine is not None:
            raise

    ctx = HostContext(
        config_dir=Path(tempfile.gettempdir()),
        logger=logging.getLogger(f"abogen.pipeline.{plugin_id}"),
        http_client=type("_StubHttpClient", (), {
            "get": staticmethod(lambda url, **kw: None),
            "post": staticmethod(lambda url, **kw: None),
        })(),
    )

    config = EngineConfig(
        device=device,
        language=language,
        model=resolved_model,
        variant_id=variant_id,
    )

    engine = manager.create_engine(plugin_id, context=ctx, model_path=resolved_path, config=config)
    return Pipeline(engine, owns_engine=True)
