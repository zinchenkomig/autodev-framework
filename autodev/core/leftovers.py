"""Remove what an agent's session left behind: dev servers, databases, browsers, containers.

Agents start them in the background and often forget them; detached, they outlive the session and
even the worker's restarts, holding memory and ports. Every session runs with its own mark in the
environment, which all its descendants inherit, so nothing else on the host is ever touched.

Docker containers are children of the Docker daemon, so the mark doesn't reach them: the session
gets a `docker` wrapper first in PATH (``bin/docker``) that labels each container it creates, and
Compose is given a project name with the mark. They are removed with their anonymous volumes:
orphaned volumes of test databases once took 12 GB of the host's disk in two days.

Files are nobody's children either. Logs, builds, screenshots, test databases and compile caches
went to the shared /tmp and stayed: 15 GB in twelve days. So a session gets a temporary directory
of its own as ``TMPDIR`` (:func:`make_tmp`), which is deleted with it (:func:`remove_tmp`), and a
starting worker deletes the ones a killed worker left (:func:`sweep_tmp`).
"""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
import signal
import tempfile
from pathlib import Path

logger = logging.getLogger(__name__)

#: Environment variable with the session's mark.
MARK = "AUTODEV_SESSION_MARK"
#: Label the `docker` wrapper puts on the session's containers.
LABEL = "autodev.session"
_BIN = Path(__file__).parent / "bin"
_DOCKER_SECONDS = 60
_GRACE_SECONDS = 3
#: Unmistakable, since the start sweep deletes everything named so (agents call their own scratch
#: directories `ad-…`), yet short: Unix sockets live under it, and their paths are limited to ~100 chars.
_TMP_PREFIX = "autodev-tmp-"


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


def env(mark: str, tmp: str | None = None) -> dict[str, str]:
    """What a session's environment needs for its leftovers to be found afterwards.

    *tmp*: the session's own temporary directory (:func:`make_tmp`).
    """
    found = {
        MARK: mark,
        "PATH": f"{_BIN}{os.pathsep}{os.environ.get('PATH', os.defpath)}",
        "COMPOSE_PROJECT_NAME": f"autodev-{mark}",
    }
    if tmp:
        # Node keeps its compile cache in the temporary directory by default, but say so: one
        # shared cache had grown to 5 GB.
        found |= {"TMPDIR": tmp, "TMP": tmp, "TEMP": tmp, "NODE_COMPILE_CACHE": f"{tmp}/node-compile-cache"}
    return found


def make_tmp() -> str:
    """A temporary directory for one session; open like /tmp, since agents start databases as other users."""
    path = tempfile.mkdtemp(prefix=_TMP_PREFIX)
    os.chmod(path, 0o1777)
    return path


def remove_tmp(path: str) -> None:
    if Path(path).name.startswith(_TMP_PREFIX):
        shutil.rmtree(path, ignore_errors=True)


def sweep_tmp() -> int:
    """Delete session directories left by a worker that was killed; call before any session starts."""
    left = list(Path(tempfile.gettempdir()).glob(f"{_TMP_PREFIX}*"))
    for path in left:
        if path.is_dir() and not path.is_symlink():
            remove_tmp(str(path))
    if left:
        logger.info("removed %d temporary director(ies) of earlier sessions", len(left))
    return len(left)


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
