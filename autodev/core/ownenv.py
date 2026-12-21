"""The worker's own Python environment, kept apart from the agents it starts.

The worker runs under ``uv run``, which puts ``VIRTUAL_ENV=<worker's .venv>`` and that venv's
``bin`` on PATH. Every Claude session inherits the worker's environment, so an agent's
``uv run --active pytest`` in a project's checkout once rebuilt the worker's venv for that
project: the delivery loop and every task then failed for hours on files that were gone.

``detach()`` removes those variables from this process, so nothing it starts can reach the
worker's venv through them. ``Guard`` notices when the venv was replaced anyway, so the worker
can exit and let systemd start it again on a repaired environment (the unit syncs it first).
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

#: Variables that point a child at this process's interpreter or environment.
_OWN = ("VIRTUAL_ENV", "VIRTUAL_ENV_PROMPT", "PYTHONHOME", "PYTHONPATH", "CONDA_PREFIX", "CONDA_DEFAULT_ENV")
#: uv's own settings for this project (``UV_PROJECT_ENVIRONMENT``, ``UV_RUN_RECURSION_DEPTH``, …).
#: Where uv keeps Python builds, tools and its cache is shared and stays.
_UV_KEPT = ("UV_CACHE_DIR", "UV_PYTHON_INSTALL_DIR", "UV_TOOL_DIR", "UV_TOOL_BIN_DIR", "UV_INDEX_URL")


def detach(env: dict[str, str] | None = None, prefix: str | None = None) -> None:
    """Remove from *env* (default: this process's) everything that leads to this process's venv."""
    target = os.environ if env is None else env
    prefix = os.path.realpath(prefix or sys.prefix)
    for key in list(target):
        if key in _OWN or (key.startswith("UV_") and key not in _UV_KEPT):
            del target[key]
    path = target.get("PATH")
    if path is not None:
        kept = [p for p in path.split(os.pathsep) if not _inside(p, prefix)]
        target["PATH"] = os.pathsep.join(kept)


def _inside(path: str, prefix: str) -> bool:
    if not path:
        return False
    real = os.path.realpath(path)
    return real == prefix or real.startswith(prefix + os.sep)


class Guard:
    """Tells whether the environment this process was started from is still the same one."""

    def __init__(self, prefix: str | None = None) -> None:
        self.marker = Path(prefix or sys.prefix) / "pyvenv.cfg"
        self.started = self._identity()

    def _identity(self) -> tuple[int, int] | None:
        try:
            stat = self.marker.stat()
        except OSError:
            return None
        return stat.st_ino, stat.st_mtime_ns

    def replaced(self) -> bool:
        """The venv was removed or created anew since start (not a venv at start: never)."""
        return self.started is not None and self._identity() != self.started
