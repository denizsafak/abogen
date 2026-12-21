#!/usr/bin/env python3
"""Build PyPI package (wheel and sdist) to ``dist`` folder for abogen."""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import Optional, Sequence

REQUIRED_WHEEL_ENTRIES = (
    "abogen/adapters/http/static/index.html",
    "abogen/resources/audiocpp_model_specs/kokoro_tts.json",
    "abogen/resources/audiocpp_model_specs/piper_tts.json",
    "abogen/resources/audiocpp_tts_catalog.json",
)


def ensure_frontend_bundle(repo_root: Path, *, skip_build: bool = False) -> Path:
    """Build the React SPA if npm is present and assert the static bundle exists."""
    static_dir = repo_root / "abogen" / "adapters" / "http" / "static"
    frontend_dir = repo_root / "frontend"

    if not skip_build and (frontend_dir / "package.json").is_file():
        npm_bin = shutil.which("npm")
        if npm_bin:
            if not (frontend_dir / "node_modules").is_dir():
                print("📦 Installing frontend dependencies (npm ci)...")
                subprocess.run([npm_bin, "ci"], cwd=str(frontend_dir), check=True)
            print("🧱 Building offline React frontend bundle (npm run build)...")
            subprocess.run([npm_bin, "run", "build"], cwd=str(frontend_dir), check=True)
        else:
            print("⚠️  npm not found on PATH; verifying pre-built frontend assets...")

    index_file = static_dir / "index.html"
    assets_dir = static_dir / "assets"
    if not index_file.is_file() or not assets_dir.is_dir():
        raise RuntimeError(
            f"Compiled frontend assets missing under {static_dir}. "
            "Run 'cd frontend && npm ci && npm run build' before building a PyPI release."
        )
    return static_dir


def verify_wheel_contents(wheel_path: Path) -> None:
    """Ensure built wheel contains both compiled SPA assets and bundled specs."""
    with zipfile.ZipFile(wheel_path, "r") as zf:
        names = set(zf.namelist())
    missing = [entry for entry in REQUIRED_WHEEL_ENTRIES if entry not in names]
    if missing:
        raise RuntimeError(
            f"Built wheel {wheel_path.name} is missing required files: {', '.join(missing)}"
        )


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Build abogen PyPI wheel and sdist.")
    parser.add_argument(
        "--skip-frontend-build",
        action="store_true",
        help="Skip running npm build and only verify existing compiled static assets.",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)

    script_dir = Path(__file__).resolve().parent
    output_dir = script_dir / "dist"

    print("🔧 abogen PyPI Package Builder")
    print("=" * 40)
    print(f"📁 Script directory: {script_dir}")
    print(f"📦 Output directory: {output_dir}")

    version = None
    version_file = script_dir / "abogen" / "VERSION"
    if version_file.is_file():
        try:
            version = version_file.read_text(encoding="utf-8").strip()
        except Exception:
            version = None
    if version:
        print(f"🔖 Package version: {version}")

    try:
        static_dir = ensure_frontend_bundle(script_dir, skip_build=args.skip_frontend_build)
        print(f"✅ Frontend bundle verified: {static_dir}")
    except Exception as exc:
        print(f"❌ {exc}", file=sys.stderr)
        return 1

    original_path = sys.path[:]
    try:
        sys.path = [p for p in sys.path if os.path.abspath(p) != str(script_dir)]
        import build  # noqa: F401
    except ImportError:
        print("📦 Installing build module...")
        subprocess.run([sys.executable, "-m", "pip", "install", "build"], check=True)
    finally:
        sys.path = original_path

    print(f"📂 Preparing output directory: {output_dir}")
    if output_dir.exists():
        shutil.rmtree(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    print("🏗️  Building PyPI package...")
    with tempfile.TemporaryDirectory() as tmpdir:
        result = subprocess.run(
            [sys.executable, "-m", "build", "-o", str(output_dir), str(script_dir)],
            check=False,
            cwd=tmpdir,
        )

    print("\n" + "=" * 40)
    if result.returncode != 0:
        print("❌ Build failed!")
        print(f"   Exit code: {result.returncode}")
        return result.returncode

    wheels = sorted(output_dir.glob("*.whl"))
    if not wheels:
        print("❌ No .whl file generated in dist/", file=sys.stderr)
        return 1

    try:
        for whl in wheels:
            verify_wheel_contents(whl)
    except Exception as exc:
        print(f"❌ Wheel verification failed: {exc}", file=sys.stderr)
        return 1

    print("✅ Build successful!")
    print(f"📦 Files created in {output_dir}:")
    for f in sorted(output_dir.iterdir()):
        print(f"   📄 {f.name} ({f.stat().st_size:,} bytes)")

    print("\n🚀 Ready for upload with:\n")
    print("   - To test on Test PyPI:")
    print(f"       python -m twine upload --repository testpypi {output_dir}/*")
    print("\n   - To upload to PyPI (when ready):")
    print(f"       python -m twine upload {output_dir}/*")
    return 0


if __name__ == "__main__":
    sys.exit(main())
