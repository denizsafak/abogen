"""Unified process-wide startup bootstrap for Abogen.

Registers the graceful shutdown hook once for every host entry point.
"""

from __future__ import annotations

_BOOTSTRAPPED = False


def bootstrap_process(*, register_shutdown: bool = True) -> None:
    """Run idempotent process-wide startup initialization."""
    global _BOOTSTRAPPED
    if _BOOTSTRAPPED:
        return
    _BOOTSTRAPPED = True

    if register_shutdown:
        from abogen import shutdown

        shutdown.register_shutdown()


def _reset_for_tests() -> None:
    """Reset bootstrap state (intended for unit tests only)."""
    global _BOOTSTRAPPED
    _BOOTSTRAPPED = False
