"""Remove what an agent's session left behind: dev servers, databases, browsers, containers.

Agents start them in the background and often forget them; detached, they outlive the session and
even the worker's restarts, holding memory and ports. Every session runs with its own mark in the
environment, which all its descendants inherit, so nothing else on the host is ever touched.

Docker containers are children of the Docker daemon, so the mark doesn't reach them: the session
gets a `docker` wrapper first in PATH (``bin/docker``) that labels each container it creates, and
Compose is given a project name with the mark. They are removed with their anonymous volumes:
orphaned volumes of test databases once took 12 GB of the host's disk in two days.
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
#: Label the `docker` wrapper puts on the session's containers.
LABEL = "autodev.session"
_BIN = Path(__file__).parent / "bin"
_DOCKER_SECONDS = 60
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


def env(mark: str) -> dict[str, str]:
    """What a session's environment needs for its leftovers to be found afterwards."""
    return {
        MARK: mark,
        "PATH": f"{_BIN}{os.pathsep}{os.environ.get('PATH', os.defpath)}",
        "COMPOSE_PROJECT_NAME": f"autodev-{mark}",
    }


async def kill(mark: str) -> None:
    await _kill_processes(mark)
    await _remove_containers(mark)


async def _remove_containers(mark: str) -> None:
    """Containers of the session, running or stopped, with their anonymous volumes."""
    try:
        ids: set[str] = set()
        for label in (f"{LABEL}={mark}", f"com.docker.compose.project=autodev-{mark}"):
            ids.update((await _docker("ps", "-aq", "--filter", f"label={label}")).split())
        if ids:
            logger.info("removing %d container(s) the agent left", len(ids))
            await _docker("rm", "-f", "-v", *sorted(ids))
    except (OSError, TimeoutError):  # no Docker on this host, or it doesn't answer
        return


async def _docker(*args: str) -> str:
    proc = await asyncio.create_subprocess_exec(
        "docker", *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL
    )
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), _DOCKER_SECONDS)
    except TimeoutError:
        proc.kill()
        raise
    return out.decode()


async def _kill_processes(mark: str) -> None:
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
