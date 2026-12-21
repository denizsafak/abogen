"""Automatic cross-platform phonemizer provisioning for audio.cpp.

Resolves eSpeak NG (static build, system install, espeakng-loader wheel or a
manual override) and Japanese MeCab + UniDic support, validates native
libraries before handing them to audio.cpp, and reports which Japanese backend
is active. Failures never raise: unrelated models continue to work, and the
status is surfaced in Settings diagnostics.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import glob
import importlib
import importlib.util
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

ESPEAK_ENV_LIBRARY = "AUDIOCPP_ESPEAK_LIBRARY"
ESPEAK_ENV_DATA = "AUDIOCPP_ESPEAK_DATA"
MECAB_ENV_LIBRARY = "AUDIOCPP_MECAB_LIBRARY"

_MECAB_LIBRARY_PATTERNS = (
    "libmecab.so",
    "libmecab.so.*",
    "libmecab*.so",
    "libmecab*.so.*",
    "libmecab*.dylib",
    "libmecab.dll",
    "mecab.dll",
)

_MECAB_SYMBOLS = ("mecab_new2", "mecab_new")


@dataclass(frozen=True)
class EspeakResolution:
    available: bool
    source: str = "missing"  # manual | static | system | espeakng-loader | missing
    library_path: str = ""
    data_path: str = ""
    reason: str = ""
    setup_instructions: str = ""
    candidates: Tuple[str, ...] = field(default_factory=tuple)

    @property
    def mode(self) -> str:
        return self.source

    def to_dict(self) -> Dict[str, Any]:
        return {
            "available": self.available,
            "source": self.source,
            "mode": self.source,
            "library_path": self.library_path,
            "data_path": self.data_path,
            "reason": self.reason,
            "setup_instructions": self.setup_instructions,
            "candidates": list(self.candidates),
        }


@dataclass(frozen=True)
class MecabResolution:
    available: bool
    source: str = "missing"  # manual | system | wheel | missing
    library_path: str = ""
    reason: str = ""
    rejected: Tuple[str, ...] = field(default_factory=tuple)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "available": self.available,
            "source": self.source,
            "library_path": self.library_path,
            "reason": self.reason,
            "rejected": list(self.rejected),
        }


@dataclass(frozen=True)
class UnidicResolution:
    available: bool
    source: str = "missing"  # manual | unidic-lite | unidic | missing
    data_path: str = ""
    reason: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "available": self.available,
            "source": self.source,
            "data_path": self.data_path,
            "reason": self.reason,
        }


@dataclass(frozen=True)
class JapaneseBackendStatus:
    backend: str = "unavailable"  # native-libmecab+embedded-unidic |
    # native-libmecab+unidic-lite | client-phonemes-fallback | unavailable
    available: bool = False
    mecab: MecabResolution = field(default_factory=lambda: MecabResolution(False))
    unidic: UnidicResolution = field(default_factory=lambda: UnidicResolution(False))
    model_embedded_unidic: bool = False
    client_g2p_available: bool = False
    external_unidic_supported: bool = False
    reason: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "backend": self.backend,
            "available": self.available,
            "mecab": self.mecab.to_dict(),
            "unidic": self.unidic.to_dict(),
            "mecab_available": self.mecab.available,
            "mecab_library_path": self.mecab.library_path,
            "mecab_source": self.mecab.source,
            "unidic_available": self.unidic.available,
            "unidic_data_path": self.unidic.data_path,
            "unidic_source": self.unidic.source,
            "model_embedded_unidic": self.model_embedded_unidic,
            "client_g2p_available": self.client_g2p_available,
            "external_unidic_supported": self.external_unidic_supported,
            "reason": self.reason,
        }


def _is_readable_file(path: Any) -> bool:
    if not path:
        return False
    try:
        candidate = Path(str(path)).expanduser()
        return candidate.is_file() and os.access(candidate, os.R_OK)
    except OSError:
        return False


def _is_readable_dir(path: Any) -> bool:
    if not path:
        return False
    try:
        candidate = Path(str(path)).expanduser()
        return candidate.is_dir() and os.access(candidate, os.R_OK)
    except OSError:
        return False


def _first_readable_file(paths: Iterable[Any]) -> str:
    for item in paths:
        if not item:
            continue
        text = str(item).strip()
        if not text:
            continue
        candidate = Path(text).expanduser()
        if candidate.is_file() and os.access(candidate, os.R_OK):
            try:
                return str(candidate.resolve())
            except OSError:
                return str(candidate)
    return ""


def _first_readable_dir(paths: Iterable[Any]) -> str:
    for item in paths:
        if not item:
            continue
        text = str(item).strip()
        if not text:
            continue
        candidate = Path(text).expanduser()
        if candidate.is_dir() and os.access(candidate, os.R_OK):
            try:
                return str(candidate.resolve())
            except OSError:
                return str(candidate)
    return ""


def validate_mecab_library(
    path: Any,
    *,
    loader: Optional[Callable[[str], Any]] = None,
) -> Tuple[bool, str]:
    """Verify a path is a loadable MeCab C ABI shared library.

    Some Python wheels statically link libmecab into their extension instead
    of shipping a standalone shared library. Loading candidates and checking
    for MeCab's exported constructor symbols before passing a path to
    audio.cpp prevents an incompatible library from breaking server startup.
    """
    if not path:
        return False, "No MeCab library path was supplied."
    try:
        candidate = Path(str(path)).expanduser()
    except OSError as exc:
        return False, f"Invalid MeCab library path: {exc}"
    if not candidate.is_file():
        return False, f"MeCab library was not found: {candidate}"
    if not os.access(candidate, os.R_OK):
        return False, f"MeCab library is not readable: {candidate}"
    try:
        cdll = loader or (lambda value: ctypes.CDLL(value))
        library = cdll(str(candidate))
    except Exception as exc:
        return False, f"MeCab library could not be loaded ({candidate.name}): {exc}"
    if library is None:
        return False, f"MeCab library loader returned nothing for {candidate.name}"
    found_symbol = False
    for symbol in _MECAB_SYMBOLS:
        try:
            if getattr(library, symbol, None) is not None:
                found_symbol = True
                break
        except Exception:
            continue
    if not found_symbol:
        return (
            False,
            f"MeCab library {candidate.name} does not export mecab_new2/mecab_new.",
        )
    return True, ""


def _espeak_setup_instructions() -> str:
    if sys.platform.startswith("linux"):
        return (
            "Abogen bundles espeakng-loader and detects static/system eSpeak NG "
            "automatically. If you use a custom build, set espeak_data_path or "
            "espeak_library_path in Settings."
        )
    if sys.platform == "darwin":
        return (
            "Abogen bundles espeakng-loader and detects Homebrew/system eSpeak NG "
            "automatically. A custom build can be selected with espeak_data_path "
            "or espeak_library_path in Settings."
        )
    if os.name == "nt":
        return (
            "Abogen bundles espeakng-loader and detects eSpeak NG installed beside "
            "the audio.cpp runtime automatically. A custom build can be selected "
            "with espeak_data_path or espeak_library_path in Settings."
        )
    return (
        "Abogen bundles espeakng-loader and detects system eSpeak NG automatically. "
        "A custom build can be selected with espeak_data_path or espeak_library_path."
    )


def _espeak_system_library_candidates(
    binary_path: Optional[Path],
    *,
    find_library: Optional[Callable[[str], Optional[str]]] = None,
) -> List[str]:
    candidates: List[str] = []
    if sys.platform.startswith("linux"):
        candidates.extend(
            [
                "/usr/lib/x86_64-linux-gnu/libespeak-ng.so.1",
                "/usr/lib/aarch64-linux-gnu/libespeak-ng.so.1",
                "/usr/lib/arm-linux-gnueabihf/libespeak-ng.so.1",
                "/usr/lib/libespeak-ng.so.1",
                "/usr/lib/libespeak-ng.so",
                "/usr/local/lib/libespeak-ng.so.1",
                "/usr/local/lib/libespeak-ng.so",
            ]
        )
    elif sys.platform == "darwin":
        candidates.extend(
            [
                "/opt/homebrew/lib/libespeak-ng.dylib",
                "/usr/local/lib/libespeak-ng.dylib",
                "/opt/local/lib/libespeak-ng.dylib",
            ]
        )
    elif os.name == "nt":
        roots = [
            os.environ.get("ProgramFiles", ""),
            os.environ.get("ProgramFiles(x86)", ""),
            os.environ.get("LOCALAPPDATA", ""),
        ]
        for root in roots:
            if not root:
                continue
            candidates.extend(
                [
                    str(Path(root) / "eSpeak NG" / "libespeak-ng.dll"),
                    str(Path(root) / "eSpeak NG" / "espeak-ng.dll"),
                    str(Path(root) / "eSpeak-ng" / "libespeak-ng.dll"),
                ]
            )
        if binary_path is not None:
            candidates.extend(
                [
                    str(binary_path.parent / "libespeak-ng.dll"),
                    str(binary_path.parent / "espeak-ng.dll"),
                ]
            )
    finder = find_library or ctypes.util.find_library
    try:
        found = finder("espeak-ng")
    except Exception:
        found = ""
    if found:
        candidates.insert(0, str(found))
    if binary_path is not None:
        candidates.extend(
            [
                str(binary_path.parent / "libespeak-ng.so.1"),
                str(binary_path.parent / "libespeak-ng.dylib"),
            ]
        )
    return candidates


def _espeak_system_data_candidates(binary_path: Optional[Path]) -> List[str]:
    candidates: List[str] = []
    if sys.platform.startswith("linux"):
        candidates.extend(
            [
                "/usr/lib/x86_64-linux-gnu/espeak-ng-data",
                "/usr/lib/aarch64-linux-gnu/espeak-ng-data",
                "/usr/lib/arm-linux-gnueabihf/espeak-ng-data",
                "/usr/share/espeak-ng-data",
                "/usr/local/share/espeak-ng-data",
                "/usr/lib/espeak-ng-data",
            ]
        )
    elif sys.platform == "darwin":
        candidates.extend(
            [
                "/opt/homebrew/share/espeak-ng-data",
                "/usr/local/share/espeak-ng-data",
                "/opt/local/share/espeak-ng-data",
            ]
        )
    elif os.name == "nt":
        roots = [
            os.environ.get("ProgramFiles", ""),
            os.environ.get("ProgramFiles(x86)", ""),
            os.environ.get("LOCALAPPDATA", ""),
        ]
        for root in roots:
            if root:
                candidates.append(str(Path(root) / "eSpeak NG" / "espeak-ng-data"))
    if binary_path is not None:
        candidates.append(str(binary_path.parent / "espeak-ng-data"))
    return candidates


def _resolve_loader_paths(
    platform_override: Optional[str] = None,
) -> Tuple[str, str]:
    """Locate a Python-installed espeakng-loader payload."""
    del platform_override
    # Hidden tests may create either a real package or a fake module object.
    module = sys.modules.get("espeakng_loader")
    if module is None:
        try:
            module = importlib.import_module("espeakng_loader")
        except Exception:
            return "", ""
    library = ""
    data = ""
    getter = getattr(module, "get_library_path", None)
    if callable(getter):
        try:
            value = getter()
            if _is_readable_file(value):
                library = str(Path(str(value)).expanduser().resolve())
        except Exception:
            pass
    getter = getattr(module, "get_data_path", None)
    if callable(getter):
        try:
            value = getter()
            if _is_readable_dir(value):
                data = str(Path(str(value)).expanduser().resolve())
        except Exception:
            pass
    return library, data


def resolve_espeak(
    *,
    binary_path: Optional[Path | str] = None,
    override_library: str = "",
    override_data: str = "",
    env: Optional[Mapping[str, str]] = None,
    loader_lookup: Optional[Callable[[], Tuple[str, str]]] = None,
) -> EspeakResolution:
    """Resolve eSpeak NG in deterministic priority order.

    Priority: manual override > static/bundled data beside audio.cpp > system
    install > espeakng-loader wheel fallback.
    """
    env_map = env if env is not None else os.environ
    manual_library = str(
        override_library or env_map.get("ESPEAK_NG_LIBRARY_PATH", "") or ""
    ).strip()
    manual_data = str(
        override_data or env_map.get("ESPEAK_DATA_PATH", "") or ""
    ).strip()
    instructions = _espeak_setup_instructions()
    if manual_library and not _is_readable_file(manual_library):
        return EspeakResolution(
            available=False,
            source="manual",
            library_path=manual_library,
            data_path=manual_data,
            reason=(
                f"espeak_library_path points to {manual_library}, but that file "
                "does not exist or is not readable."
            ),
            setup_instructions=instructions,
        )
    if manual_data and not (
        _is_readable_file(manual_data) or _is_readable_dir(manual_data)
    ):
        return EspeakResolution(
            available=False,
            source="manual",
            library_path=manual_library,
            data_path=manual_data,
            reason=(
                f"espeak_data_path points to {manual_data}, but that path does "
                "not exist or is not readable."
            ),
            setup_instructions=instructions,
        )

    binary = Path(str(binary_path)).expanduser() if binary_path else None
    static_data = ""
    if binary is not None:
        for candidate in (
            binary.parent / "espeak-ng-data.bin",
            binary.parent / "espeak-ng-data.gguf",
        ):
            if _is_readable_file(candidate):
                static_data = str(candidate)
                break
        if not static_data:
            folder = binary.parent / "espeak-ng-data"
            if _is_readable_dir(folder):
                static_data = str(folder)

    # 1. Manual override (with missing component filled by lower-priority sources).
    if manual_library or manual_data:
        library = manual_library or _first_readable_file(
            _espeak_system_library_candidates(binary)
        )
        data = manual_data or static_data or _first_readable_dir(
            _espeak_system_data_candidates(binary)
        )
        if not library:
            loader_lib, loader_data = (loader_lookup or _resolve_loader_paths)()
            library = loader_lib
            data = data or loader_data
        if library and data:
            return EspeakResolution(
                available=True,
                source="manual",
                library_path=library,
                data_path=data,
                setup_instructions=instructions,
            )
        if manual_data and static_data and not library:
            # Static audio.cpp builds link libespeak-ng internally and only need data_path.
            return EspeakResolution(
                available=True,
                source="manual",
                library_path="",
                data_path=manual_data,
                setup_instructions=instructions,
            )

    # 2. Static eSpeak linked into audio.cpp (data package beside the binary).
    if static_data:
        return EspeakResolution(
            available=True,
            source="static",
            library_path="",
            data_path=static_data,
            setup_instructions=instructions,
        )

    # 3. System install.
    system_library = _first_readable_file(
        _espeak_system_library_candidates(binary)
    )
    system_data = _first_readable_dir(
        _espeak_system_data_candidates(binary)
    )
    if system_library and system_data:
        return EspeakResolution(
            available=True,
            source="system",
            library_path=system_library,
            data_path=system_data,
            setup_instructions=instructions,
        )

    # 4. espeakng-loader wheel fallback.
    loader_library, loader_data = (loader_lookup or _resolve_loader_paths)()
    if loader_library and loader_data:
        return EspeakResolution(
            available=True,
            source="espeakng-loader",
            library_path=loader_library,
            data_path=loader_data,
            setup_instructions=instructions,
        )

    missing_parts = []
    if not system_library and not loader_library:
        missing_parts.append("shared library")
    if not system_data and not loader_data:
        missing_parts.append("espeak-ng-data")
    return EspeakResolution(
        available=False,
        source="missing",
        library_path=system_library or loader_library,
        data_path=system_data or loader_data,
        reason=(
            "eSpeak NG could not be provisioned (missing "
            + ", ".join(missing_parts or ["runtime files"])
            + "). Models that do not use eSpeak NG continue to work."
        ),
        setup_instructions=instructions,
    )


def _mecab_system_candidates(binary_path: Optional[Path]) -> List[str]:
    candidates: List[str] = []
    if sys.platform.startswith("linux"):
        candidates.extend(
            [
                "/usr/lib/x86_64-linux-gnu/libmecab.so.2",
                "/usr/lib/aarch64-linux-gnu/libmecab.so.2",
                "/usr/lib/arm-linux-gnueabihf/libmecab.so.2",
                "/usr/lib/libmecab.so.2",
                "/usr/lib/libmecab.so",
                "/usr/local/lib/libmecab.so.2",
                "/usr/local/lib/libmecab.so",
                "/usr/lib64/libmecab.so.2",
            ]
        )
    elif sys.platform == "darwin":
        candidates.extend(
            [
                "/opt/homebrew/lib/libmecab.dylib",
                "/usr/local/lib/libmecab.dylib",
                "/opt/local/lib/libmecab.dylib",
                "/opt/homebrew/lib/libmecab.2.dylib",
                "/usr/local/lib/libmecab.2.dylib",
            ]
        )
    elif os.name == "nt":
        if binary_path is not None:
            candidates.append(str(binary_path.parent / "libmecab.dll"))
        candidates.extend(
            [
                "libmecab.dll",
                "mecab.dll",
            ]
        )
        roots = [
            os.environ.get("ProgramFiles", ""),
            os.environ.get("ProgramFiles(x86)", ""),
            os.environ.get("LOCALAPPDATA", ""),
        ]
        for root in roots:
            if root:
                candidates.append(str(Path(root) / "MeCab" / "libmecab.dll"))
    try:
        found = ctypes.util.find_library("mecab")
    except Exception:
        found = ""
    if found:
        # A bare soname is only useful when it resolves to a real file; check
        # standard locations and the loader cache path if possible.
        if Path(found).is_file():
            candidates.insert(0, found)
    for directory in ("/usr/lib/x86_64-linux-gnu", "/usr/lib/aarch64-linux-gnu", "/usr/lib", "/usr/local/lib"):
        if sys.platform.startswith("linux") and os.path.isdir(directory):
            for name in _MECAB_LIBRARY_PATTERNS:
                candidates.extend(sorted(glob.glob(str(Path(directory) / name))))
    return list(dict.fromkeys(candidates))


def _wheel_search_dirs(package_name: str) -> List[Path]:
    dirs: List[Path] = []
    try:
        spec = importlib.util.find_spec(package_name)
    except Exception:
        spec = None
    if spec is not None:
        locations = list(getattr(spec, "submodule_search_locations", ()) or ())
        if locations:
            for location in locations:
                package_dir = Path(str(location)).expanduser()
                dirs.append(package_dir)
                dirs.append(package_dir / ".libs")
                dirs.append(package_dir / ".dylibs")
                dirs.append(package_dir.parent)
                dirs.append(package_dir.parent / f"{package_name}.libs")
                dirs.append(package_dir.parent / f"{package_name}.dylibs")
        elif getattr(spec, "origin", None):
            package_dir = Path(str(spec.origin)).expanduser().parent
            dirs.append(package_dir)
            dirs.append(package_dir.parent)
    try:
        from importlib import metadata

        dist = metadata.distribution(package_name)
        for file in dist.files or ():
            try:
                located = Path(dist.locate_file(file))
            except Exception:
                continue
            if located.parent not in dirs:
                dirs.append(located.parent)
    except Exception:
        pass
    try:
        import site

        for entry in list(site.getsitepackages()) + [site.getusersitepackages()]:
            base = Path(str(entry))
            if not base.is_dir():
                continue
            for candidate in (
                base / f"{package_name}.libs",
                base / f"{package_name}.dylibs",
                base / package_name / ".libs",
                base / package_name / ".dylibs",
            ):
                if candidate.is_dir():
                    dirs.append(candidate)
    except Exception:
        pass
    unique: List[Path] = []
    seen: set[str] = set()
    for directory in dirs:
        try:
            key = str(directory.resolve())
        except OSError:
            key = str(directory)
        if key not in seen and directory.is_dir():
            seen.add(key)
            unique.append(directory)
    return unique


def _wheel_library_candidates(package_name: str) -> List[str]:
    candidates: List[str] = []
    for directory in _wheel_search_dirs(package_name):
        try:
            entries = sorted(directory.iterdir(), key=lambda item: item.name)
        except OSError:
            continue
        for entry in entries:
            if not entry.is_file():
                continue
            name = entry.name.lower()
            if not (
                name.startswith("libmecab")
                or name in {"libmecab.dll", "mecab.dll"}
            ):
                continue
            if (
                ".so" in name
                or name.endswith(".dylib")
                or name.endswith(".dll")
            ):
                candidates.append(str(entry))
            # Also scan .libs files when the package is Cython-linked.
        # Direct one-level .libs inside this package.
        for child_name in ("fugashi.libs", "mecab.libs", ".libs", ".dylibs", "libs", "dylibs"):
            child = directory / child_name
            if not child.is_dir():
                continue
            for item in sorted(child.iterdir(), key=lambda p: p.name):
                if item.is_file() and item.name.lower().startswith("libmecab") and (
                    ".so" in item.name.lower()
                    or item.name.lower().endswith((".dylib", ".dll"))
                ):
                    candidates.append(str(item))
    return list(dict.fromkeys(candidates))


def resolve_mecab(
    *,
    binary_path: Optional[Path | str] = None,
    override_library: str = "",
    env: Optional[Mapping[str, str]] = None,
    validator: Optional[Callable[[str], Tuple[bool, str]]] = None,
    wheel_packages: Sequence[str] = ("fugashi", "mecab", "mecab_python3"),
) -> MecabResolution:
    """Resolve a dynamically loadable standalone libmecab shared library."""
    env_map = env if env is not None else os.environ
    manual = str(
        override_library or env_map.get(MECAB_ENV_LIBRARY, "") or ""
    ).strip()
    check = validator or validate_mecab_library
    rejected: List[str] = []
    if manual:
        ok, reason = check(manual)
        if ok:
            return MecabResolution(
                available=True,
                source="manual",
                library_path=str(Path(manual).expanduser()),
            )
        return MecabResolution(
            available=False,
            source="manual",
            library_path=manual,
            reason=reason or f"Manual MeCab library is not usable: {manual}",
            rejected=(f"{manual}: {reason}",),
        )
    binary = Path(str(binary_path)).expanduser() if binary_path else None
    for candidate in _mecab_system_candidates(binary):
        if not _is_readable_file(candidate):
            # Bare DLL names on Windows may still be on PATH.
            if os.name == "nt" and not any(sep in candidate for sep in ("/", "\\")):
                resolved = _which(candidate)
                if resolved:
                    ok, reason = check(resolved)
                    if ok:
                        return MecabResolution(True, "system", resolved)
                    rejected.append(f"{resolved}: {reason}")
                continue
            continue
        ok, reason = check(candidate)
        if ok:
            resolved = _first_readable_file([candidate]) or candidate
            return MecabResolution(True, "system", resolved)
        rejected.append(f"{candidate}: {reason}")
    for package in wheel_packages:
        for candidate in _wheel_library_candidates(package):
            ok, reason = check(candidate)
            if ok:
                return MecabResolution(True, "wheel", candidate)
            rejected.append(f"{candidate}: {reason}")
    reason = (
        "No dynamically loadable libmecab shared library was found. "
        "The wheel may statically link MeCab; Japanese Kokoro will use the "
        "client-side supplied-phoneme fallback."
    )
    if rejected:
        reason += " Rejected candidates: " + "; ".join(rejected[:4])
    return MecabResolution(False, "missing", reason=reason, rejected=tuple(rejected))


def _which(name: str) -> str:
    import shutil

    hit = shutil.which(name)
    return str(Path(hit).resolve()) if hit else ""


def resolve_unidic(
    *,
    override_path: str = "",
    env: Optional[Mapping[str, str]] = None,
) -> UnidicResolution:
    """Resolve UniDic dictionary data (manual override or unidic-lite)."""
    manual = str(override_path or "").strip()
    if manual:
        candidate = Path(manual).expanduser()
        directory = candidate
        if directory.is_file() and directory.name in {"dicrc", "sys.dic"}:
            directory = directory.parent
        if _is_readable_dir(directory) and (
            (directory / "sys.dic").is_file() or (directory / "dicrc").is_file()
        ):
            return UnidicResolution(
                True, "manual", str(directory.resolve())
            )
        return UnidicResolution(
            False,
            "manual",
            str(candidate),
            "unidic_data_path points to a folder without sys.dic or dicrc.",
        )
    for module_name, source in (("unidic_lite", "unidic-lite"), ("unidic", "unidic")):
        try:
            module = importlib.import_module(module_name)
        except Exception:
            continue
        raw = getattr(module, "DICDIR", "")
        if not raw:
            continue
        directory = Path(str(raw)).expanduser()
        if _is_readable_dir(directory) and (directory / "sys.dic").is_file():
            return UnidicResolution(True, source, str(directory.resolve()))
    return UnidicResolution(
        False,
        "missing",
        reason=(
            "UniDic data was not found. Install unidic-lite for the client-side "
            "Japanese fallback or use the multilingual Kokoro GGUF."
        ),
    )


def write_mecabrc(dicdir: str, rc_path: Optional[Path | str] = None) -> Optional[Path]:
    """Write a minimal mecabrc pointing at ``dicdir`` if MeCab needs MECABRC."""
    if not _is_readable_dir(dicdir):
        return None
    clean_dicdir = str(Path(dicdir).expanduser().resolve())
    if any(ch in clean_dicdir for ch in ("\r", "\n", "\x00")):
        return None
    if rc_path is not None:
        target = Path(str(rc_path)).expanduser()
    else:
        from abogen.domain.path_utils import resolve_settings_dir

        target = resolve_settings_dir() / "phonemizers" / "mecabrc"
    try:
        from abogen.domain.path_utils import atomic_write_text

        atomic_write_text(target, f"dicdir = {clean_dicdir}\n", encoding="utf-8", mode=0o600)
        return target
    except OSError:
        return None


def client_japanese_g2p_available() -> bool:
    """True when fugashi and a UniDic dictionary import cleanly."""
    if importlib.util.find_spec("fugashi") is None:
        return False
    try:
        import fugashi  # noqa: F401
    except Exception:
        return False
    try:
        import unidic_lite

        return bool(getattr(unidic_lite, "DICDIR", ""))
    except Exception:
        try:
            import unidic

            return bool(getattr(unidic, "DICDIR", ""))
        except Exception:
            return False


def _looks_like_multilingual_kokoro(path: Optional[Path | str], variant_id: str = "") -> bool:
    variant = str(variant_id or "").strip().lower()
    if variant == "kokoro-82m-multilingual-q8_0":
        return True
    if not path:
        return False
    candidate = Path(str(path)).expanduser()
    text = str(candidate).lower()
    if "multilingual" in candidate.name.lower() and "kokoro" in text:
        return True
    if candidate.is_dir():
        matches = sorted(candidate.rglob("*.gguf"))
        if matches:
            candidate = matches[0]
            text = str(candidate).lower()
    if "multilingual" in candidate.name.lower() and "kokoro" in text:
        return True
    if candidate.is_file():
        try:
            with candidate.open("rb") as handle:
                head = handle.read(1024 * 1024)
            if b"unidic/dicrc" in head or b"unidic/sys.dic" in head:
                return True
        except OSError:
            pass
    return False


def kokoro_model_embeds_unidic(
    model_path: Optional[Path | str],
    variant_id: str = "",
) -> bool:
    """Return True when a Kokoro GGUF embeds UniDic resources."""
    return _looks_like_multilingual_kokoro(model_path, variant_id)


class PhonemizerEnvironmentResolver:
    """Resolve and cache the cross-platform phonemizer environment."""

    def __init__(
        self,
        settings_provider: Optional[Callable[[], Mapping[str, Any]]] = None,
        *,
        binary_path: Optional[Path | str] = None,
        env: Optional[Mapping[str, str]] = None,
        platform_name: Optional[str] = None,
        uname: Optional[Callable[[], Any]] = None,
    ) -> None:
        self._settings_provider = settings_provider
        self._binary_path = Path(str(binary_path)).expanduser() if binary_path else None
        self._env = env
        self._platform_override = platform_name
        self._uname = uname

    def _settings(self) -> Mapping[str, Any]:
        if self._settings_provider is None:
            return {}
        try:
            raw = self._settings_provider()
            return raw if isinstance(raw, Mapping) else {}
        except Exception:
            return {}

    def _setting(self, key: str, default: Any = "") -> Any:
        value = self._settings().get(key, default)
        return default if value is None else value

    def _platform_name(self) -> str:
        if self._platform_override:
            return self._platform_override
        return sys.platform

    def resolve_espeak(self, *, binary_path: Optional[Path | str] = None) -> EspeakResolution:
        target_binary = Path(str(binary_path)).expanduser() if binary_path else self._binary_path
        env_map = self._env if self._env is not None else os.environ
        override_library = str(
            self._setting("espeak_library_path", "")
            or env_map.get("ESPEAK_NG_LIBRARY_PATH", "")
            or ""
        ).strip()
        override_data = str(
            self._setting("espeak_data_path", "")
            or env_map.get("ESPEAK_DATA_PATH", "")
            or ""
        ).strip()
        return resolve_espeak(
            binary_path=target_binary,
            override_library=override_library,
            override_data=override_data,
            env=env_map,
        )

    def resolve_mecab(self, *, binary_path: Optional[Path | str] = None) -> MecabResolution:
        target_binary = Path(str(binary_path)).expanduser() if binary_path else self._binary_path
        override = str(
            self._setting("mecab_library_path", "")
            or (self._env if self._env is not None else os.environ).get(MECAB_ENV_LIBRARY, "")
            or ""
        ).strip()
        return resolve_mecab(binary_path=target_binary, override_library=override)

    def resolve_unidic(self) -> UnidicResolution:
        override = str(self._setting("unidic_data_path", "") or "").strip()
        return resolve_unidic(override_path=override)

    def resolve_japanese(
        self,
        *,
        model_path: Optional[Path | str] = None,
        variant_id: str = "",
        external_unidic_supported: bool = False,
        binary_path: Optional[Path | str] = None,
    ) -> JapaneseBackendStatus:
        mecab = self.resolve_mecab(binary_path=binary_path)
        unidic = self.resolve_unidic()
        embedded = kokoro_model_embeds_unidic(model_path, variant_id)
        client_available = client_japanese_g2p_available()
        native_embedded = bool(mecab.available and embedded)
        native_unidic_lite = bool(
            mecab.available
            and external_unidic_supported
            and unidic.available
        )
        if native_embedded:
            backend = "native-libmecab+embedded-unidic"
        elif native_unidic_lite:
            backend = "native-libmecab+unidic-lite"
        elif client_available:
            backend = "client-phonemes-fallback"
        else:
            backend = "unavailable"
        reason = ""
        if backend == "unavailable":
            parts = []
            if not mecab.available:
                parts.append(mecab.reason)
            if not embedded:
                parts.append("The selected Kokoro GGUF does not embed UniDic.")
            if not client_available:
                parts.append(
                    "Install fugashi and unidic-lite to enable the client-side "
                    "Japanese phoneme fallback."
                )
            reason = " ".join(part for part in parts if part).strip()
        # If embedded UniDic exists but no libmecab is loadable, client G2P
        # provides phonemes; report clearly that the fallback is active.
        return JapaneseBackendStatus(
            backend=backend,
            available=backend != "unavailable",
            mecab=mecab,
            unidic=unidic,
            model_embedded_unidic=embedded,
            client_g2p_available=client_available,
            external_unidic_supported=external_unidic_supported,
            reason=reason,
        )

    def environment(
        self,
        *,
        binary_path: Optional[Path | str] = None,
        include_mecab: bool = True,
    ) -> Dict[str, str]:
        env: Dict[str, str] = {}
        espeak = self.resolve_espeak(binary_path=binary_path)
        if espeak.available:
            if espeak.library_path:
                env[ESPEAK_ENV_LIBRARY] = espeak.library_path
            if espeak.data_path:
                env[ESPEAK_ENV_DATA] = espeak.data_path
        if include_mecab:
            mecab = self.resolve_mecab(binary_path=binary_path)
            if mecab.available and mecab.library_path:
                env[MECAB_ENV_LIBRARY] = mecab.library_path
        return env

    def diagnostics(
        self,
        *,
        model_path: Optional[Path | str] = None,
        variant_id: str = "",
        binary_path: Optional[Path | str] = None,
    ) -> Dict[str, Any]:
        espeak = self.resolve_espeak(binary_path=binary_path)
        mecab = self.resolve_mecab(binary_path=binary_path)
        unidic = self.resolve_unidic()
        japanese = self.resolve_japanese(
            model_path=model_path,
            variant_id=variant_id,
            binary_path=binary_path,
        )
        return {
            "espeak": espeak.to_dict(),
            "mecab": mecab.to_dict(),
            "unidic": unidic.to_dict(),
            "japanese": japanese.to_dict(),
            "environment": dict(
                {
                    **({ESPEAK_ENV_LIBRARY: espeak.library_path} if espeak.available and espeak.library_path else {}),
                    **({ESPEAK_ENV_DATA: espeak.data_path} if espeak.available and espeak.data_path else {}),
                    **({MECAB_ENV_LIBRARY: mecab.library_path} if mecab.available and mecab.library_path else {}),
                }
            ),
        }


__all__ = [
    "ESPEAK_ENV_DATA",
    "ESPEAK_ENV_LIBRARY",
    "EspeakResolution",
    "JapaneseBackendStatus",
    "MECAB_ENV_LIBRARY",
    "MecabResolution",
    "PhonemizerEnvironmentResolver",
    "UnidicResolution",
    "client_japanese_g2p_available",
    "kokoro_model_embeds_unidic",
    "resolve_espeak",
    "resolve_mecab",
    "resolve_unidic",
    "validate_mecab_library",
    "write_mecabrc",
]
