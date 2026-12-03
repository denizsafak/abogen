"""A child process must never block because its output can't be shown."""

from __future__ import annotations

import subprocess
import sys

import pytest

from abogen.utils import create_process


class BrokenConsole:
    def write(self, text):
        raise UnicodeEncodeError("charmap", "x", 0, 1, "cannot encode")

    def flush(self):
        pass


@pytest.mark.parametrize("text", [True, False])
@pytest.mark.parametrize("stdout", [None, BrokenConsole()], ids=["pythonw", "broken"])
def test_output_is_drained_without_a_usable_console(monkeypatch, stdout, text):
    monkeypatch.setattr(sys, "stdout", stdout)
    # Far more than a pipe buffer holds
    process = create_process([sys.executable, "-c", "print('x' * 300_000)"], text=text)
    try:
        assert process.wait(timeout=30) == 0
    except subprocess.TimeoutExpired:
        pytest.fail("the process is blocked on a full output pipe")
    finally:
        process.kill()
