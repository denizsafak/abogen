"""Worker shutdown and parent-death contracts.

The tests spawn real ``abogen.tts_plugin.worker`` processes so the parent
watchdog and the shutdown hooks are exercised for real, not mocked.
"""

from __future__ import annotations

import os
import select
import signal
import subprocess
import sys
import tempfile
import textwrap
import time
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
_WORKER_MODULE = "abogen.tts_plugin.worker"


def _spawn_worker(env_extra: dict[str, str] | None = None) -> subprocess.Popen[str]:
    env = dict(os.environ)
    env.update(env_extra or {})
    env.setdefault("ABOGEN_PARENT_PID", str(os.getpid()))
    proc = subprocess.Popen(
        [sys.executable, "-m", _WORKER_MODULE],
        cwd=str(REPO_ROOT),
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        bufsize=1,
    )
    line = proc.stdout.readline() if proc.stdout is not None else ""
    assert '"ready"' in line, line
    return proc


def _pid_alive(pid: int) -> bool:
    """True while ``pid`` is a live (non-zombie) process."""
    stat_path = Path(f"/proc/{pid}/stat")
    if not stat_path.exists():
        return False
    try:
        stat = stat_path.read_text(encoding="utf-8", errors="replace")
        state = stat.rsplit(")", 1)[1].split()[0]
    except (OSError, IndexError):
        return False
    return state != "Z"


def _wait_until(predicate, timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.05)
    return predicate()


def _force_kill(proc: subprocess.Popen[str] | None) -> None:
    if proc is None:
        return
    if proc.poll() is None:
        try:
            proc.kill()
        except OSError:
            pass
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        pass
    for stream in (proc.stdin, proc.stdout, proc.stderr):
        try:
            if stream is not None:
                stream.close()
        except OSError:
            pass


def test_request_shutdown_stops_workers_and_removes_temp_dirs(tmp_path: Path) -> None:
    from abogen import shutdown
    from abogen.application import cleanup

    shutdown.reset_shutdown_for_tests()
    worker = None
    temp_dir = Path(tempfile.mkdtemp(prefix="abogen-worker-", dir=str(tmp_path)))
    try:
        worker = _spawn_worker()
        worker_pid = worker.pid
        shutdown.register_child_pid(worker_pid)
        (temp_dir / "result.wav").write_bytes(b"RIFF")
        cleanup.register_worker_temp_dir(temp_dir)

        shutdown.request_shutdown()

        assert worker.wait(timeout=10) is not None
        assert _wait_until(lambda: not _pid_alive(worker_pid), 3.0) is True
        assert temp_dir.exists() is False
        leftovers = list(tmp_path.glob("abogen-worker-*"))
        assert leftovers == []
    finally:
        _force_kill(worker)
        shutdown.reset_shutdown_for_tests()
        from abogen.application.engines.residency import reset_residency_manager

        reset_residency_manager()


def test_app_runtime_close_stops_a_residency_worker(tmp_path: Path, monkeypatch) -> None:
    from abogen.adapters.http.runtime import create_default_runtime
    from abogen.application.engines import residency as residency_module
    from abogen.application.engines.residency import (
        MemorySnapshot,
        ModelResidencyManager,
    )

    spawned: list[subprocess.Popen[str]] = []

    class _WorkerOwnedEngine:
        def __init__(self) -> None:
            self.proc = _spawn_worker()
            spawned.append(self.proc)

        def unload(self) -> None:
            pass

        def dispose(self) -> None:
            if self.proc.poll() is None:
                self.proc.terminate()

    def _factory(engine_id: str, *, device: str = "cpu", language: str = "en-US"):
        del engine_id, device, language
        return _WorkerOwnedEngine()

    def _probe() -> MemorySnapshot:
        return MemorySnapshot(
            gpu_available=False,
            ram_total_bytes=64 * 1024**3,
            ram_free_bytes=48 * 1024**3,
            ram_used_bytes=16 * 1024**3,
        )

    manager = ModelResidencyManager(
        engine_factory=_factory,
        memory_probe=_probe,
        start_reaper=False,
    )
    monkeypatch.setattr(
        residency_module, "get_residency_manager", lambda: manager
    )
    runtime = create_default_runtime(
        db_path=tmp_path / "abogen.db",
        uploads_dir=tmp_path / "uploads",
        outputs_dir=tmp_path / "outputs",
        fs_roots=[tmp_path / "uploads", tmp_path / "outputs"],
        auto_start_worker=False,
        register_shutdown=False,
    )
    try:
        with manager.acquire(
            "omnivoice",
            "omnivoice-0.6b",
            tmp_path / "weights",
            "preset_voices",
            "cpu",
            priority="preview",
            timeout=5.0,
        ) as engine:
            assert engine is not None

        runtime.close()

        assert len(spawned) == 1
        proc = spawned[0]
        assert proc.wait(timeout=10) is not None
        assert _wait_until(lambda: not _pid_alive(proc.pid), 3.0) is True
    finally:
        for proc in spawned:
            _force_kill(proc)
        try:
            runtime.close()
        except Exception:
            pass


@pytest.mark.skipif(
    not sys.platform.startswith("linux"),
    reason="uses /proc to confirm a worker pid is really gone",
)
def test_worker_exits_after_its_parent_is_killed(tmp_path: Path) -> None:
    helper_script = textwrap.dedent(
        """
        import os
        import subprocess
        import sys
        import time

        repo = sys.argv[1]
        env = dict(os.environ)
        env["ABOGEN_PARENT_PID"] = str(os.getpid())
        proc = subprocess.Popen(
            [sys.executable, "-m", "abogen.tts_plugin.worker"],
            cwd=repo,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            bufsize=1,
        )
        line = proc.stdout.readline()
        print(line.strip(), flush=True)
        print(proc.pid, flush=True)
        while True:
            time.sleep(1)
        """
    )
    helper_script_path = tmp_path / "spawn_worker_parent.py"
    helper_script_path.write_text(helper_script, encoding="utf-8")
    helper = subprocess.Popen(
        [sys.executable, str(helper_script_path), str(REPO_ROOT)],
        cwd=str(REPO_ROOT),
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        bufsize=1,
    )
    worker_pid = 0
    try:
        ready, _, _ = select.select([helper.stdout], [], [], 20)
        assert ready, "the helper parent did not report a ready worker"
        ready_line = helper.stdout.readline()
        pid_line = helper.stdout.readline()
        assert '"ready"' in ready_line, ready_line
        worker_pid = int(pid_line.strip())
        assert _pid_alive(worker_pid) is True

        os.kill(helper.pid, signal.SIGKILL)
        helper.wait(timeout=10)
        assert _wait_until(lambda: not _pid_alive(worker_pid), 3.0) is True
    finally:
        if worker_pid:
            try:
                os.kill(worker_pid, signal.SIGKILL)
            except OSError:
                pass
        _force_kill(helper)


@pytest.mark.skipif(
    not sys.platform.startswith("linux"),
    reason="the regression is specific to Linux PR_SET_PDEATHSIG thread semantics",
)
def test_parent_guard_from_a_short_lived_thread_keeps_the_worker_alive() -> None:
    """Arming the guard from an exiting thread must not kill the process.

    Linux PR_SET_PDEATHSIG is tied to the spawning thread, not the parent
    process. FastAPI sync endpoints run on short-lived anyio worker threads,
    so a guard armed there must survive that thread exiting.
    """
    helper_script = textwrap.dedent(
        """
        import threading
        import time

        from abogen.tts_plugin import worker

        class _State:
            def unload(self):
                pass

        def arm():
            worker._install_parent_guard(_State())

        thread = threading.Thread(target=arm)
        thread.start()
        thread.join()
        # The spawning thread is gone now; the process must still be here.
        time.sleep(1.0)
        print("alive", flush=True)
        time.sleep(5)
        """
    )
    env = dict(os.environ)
    env["ABOGEN_PARENT_PID"] = str(os.getpid())
    helper = subprocess.Popen(
        [sys.executable, "-c", helper_script],
        cwd=str(REPO_ROOT),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        bufsize=1,
    )
    try:
        ready, _, _ = select.select([helper.stdout], [], [], 20)
        assert ready, "the helper did not report back after arming the guard"
        assert helper.stdout.readline().strip() == "alive"
        assert helper.poll() is None, "the worker died with its spawning thread"
    finally:
        _force_kill(helper)
