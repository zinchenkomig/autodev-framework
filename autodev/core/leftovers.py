"""Kill what an agent's session left running: dev servers, databases, browsers.

Agents start them in the background and often forget them; detached, they outlive the session and
even the worker's restarts, holding memory and ports. Every session runs with its own mark in the
environment, which all its descendants inherit, so nothing else on the host is ever touched.
"""

from __future__ import annotations

import asyncio
import logging
import os
import signal
from pathlib import Path

logger = logging.getLogger(__name__)

#: Environment variable with the session's mark.
MARK = "AUTODEV_SESSION_MARK"
_GRACE_SECONDS = 3


def marked(mark: str) -> list[int]:
    """Processes started within the session marked *mark*."""
    needle = f"{MARK}={mark}".encode()
    found = []
    for entry in Path("/proc").glob("[0-9]*"):
        try:
            if needle in (entry / "environ").read_bytes().split(b"\0"):
                found.append(int(entry.name))
        except OSError:  # gone meanwhile, or not ours to read
            continue
    return found


async def kill(mark: str) -> None:
    left = marked(mark)
    if not left:
        return
    logger.info("stopping %d process(es) the agent left running", len(left))
    _signal(left, signal.SIGTERM)
    for _ in range(_GRACE_SECONDS * 10):
        await asyncio.sleep(0.1)
        if not (left := marked(mark)):
            return
    _signal(left, signal.SIGKILL)


def _signal(pids: list[int], sig: signal.Signals) -> None:
    for pid in pids:
        try:
            os.kill(pid, sig)
        except OSError:
            continue
