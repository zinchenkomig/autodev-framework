"""Processes an agent's session leaves behind."""

from __future__ import annotations

import os
import subprocess

from autodev.core import leftovers


async def test_kills_only_the_session_own_processes() -> None:
    def start(mark: str) -> subprocess.Popen:
        return subprocess.Popen(["sleep", "60"], env={**os.environ, leftovers.MARK: mark}, start_new_session=True)

    ours, other = start("a1"), start("b2")
    try:
        assert leftovers.marked("a1") == [ours.pid]
        await leftovers.kill("a1")
        assert ours.wait(timeout=5) != 0 and other.poll() is None
    finally:
        other.kill()
        other.wait()
