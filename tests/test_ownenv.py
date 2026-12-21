"""The worker's own venv stays out of reach of the sessions it starts, and a replaced one is noticed."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from autodev.core import ownenv
from autodev.core.claude import ClaudeRunner
from autodev.core.shell import git_env
from autodev.worker import loop
from tests.test_host_units import UNITS


def _uv_run_env(venv: Path) -> dict[str, str]:
    """What ``uv run`` gives the worker."""
    return {
        "VIRTUAL_ENV": str(venv),
        "UV_RUN_RECURSION_DEPTH": "1",
        "UV_PROJECT_ENVIRONMENT": str(venv),
        "UV_CACHE_DIR": "/var/cache/uv",
        "PYTHONPATH": "/opt/autodev",
        "PATH": os.pathsep.join([str(venv / "bin"), "/root/.local/bin", "/usr/bin"]),
        "HOME": "/root",
    }


def test_detach_leaves_no_way_to_the_workers_venv(tmp_path: Path) -> None:
    """An agent's `uv run --active`, `pip install` or bare `python` must not land in the worker's venv."""
    venv = tmp_path / ".venv"
    (venv / "bin").mkdir(parents=True)
    env = _uv_run_env(venv)

    ownenv.detach(env, prefix=str(venv))

    assert not [k for k, v in env.items() if str(venv) in v], env
    assert env == {"UV_CACHE_DIR": "/var/cache/uv", "PATH": "/root/.local/bin:/usr/bin", "HOME": "/root"}


def test_sessions_and_commands_start_without_the_workers_venv(tmp_path: Path, monkeypatch) -> None:
    """Claude sessions get os.environ plus their own additions, so the process itself must be clean."""
    venv = tmp_path / ".venv"
    (venv / "bin").mkdir(parents=True)
    for key, value in _uv_run_env(venv).items():
        monkeypatch.setenv(key, value)

    ownenv.detach(prefix=str(venv))

    session = {**os.environ, **ClaudeRunner(str(tmp_path), env=git_env("token")).options().env}
    assert "VIRTUAL_ENV" not in session and "UV_PROJECT_ENVIRONMENT" not in session
    assert str(venv) not in session["PATH"]
    child = subprocess.run(
        [sys.executable, "-c", "import os; print(os.environ.get('VIRTUAL_ENV'))"], capture_output=True, text=True
    )
    assert child.stdout.strip() == "None"


def test_worker_detaches_before_starting_agents(monkeypatch) -> None:
    import asyncio

    from autodev import main

    calls: list[str] = []
    monkeypatch.setattr(ownenv, "detach", lambda: calls.append("detach"))

    class FakeWorker:
        def __init__(self, ctx) -> None:
            pass

        async def run(self) -> None:
            calls.append("run")

    monkeypatch.setattr(loop, "Worker", FakeWorker)
    monkeypatch.setattr("autodev.worker.context.WorkerContext", lambda **kw: None)
    asyncio.run(main.run_worker(None, None))  # type: ignore[arg-type]
    assert calls == ["detach", "run"]


def test_guard_notices_a_recreated_or_removed_venv(tmp_path: Path) -> None:
    marker = tmp_path / "pyvenv.cfg"
    marker.write_text("version_info = 3.14.3\n")
    guard = ownenv.Guard(str(tmp_path))
    assert not guard.replaced()

    marker.unlink()
    assert guard.replaced()
    os.utime(tmp_path)
    marker.write_text("version_info = 3.13.12\nprompt = greatalerter\n")
    os.utime(marker, ns=(1, 1))
    assert guard.replaced()


def test_guard_is_quiet_outside_a_venv(tmp_path: Path) -> None:
    assert not ownenv.Guard(str(tmp_path)).replaced()


def test_worker_exits_when_its_venv_is_replaced(tmp_path: Path, monkeypatch) -> None:
    """With the venv gone every tick and task fails; only a restart on a repaired venv helps."""
    marker = tmp_path / "pyvenv.cfg"
    marker.write_text("")
    worker = loop.Worker.__new__(loop.Worker)
    worker._own_env = ownenv.Guard(str(tmp_path))
    exits: list[int] = []
    monkeypatch.setattr(loop.os, "_exit", exits.append)

    worker.check_own_env()
    assert exits == []
    marker.unlink()
    worker.check_own_env()
    assert exits == [loop.EXIT_OWN_ENV]


def test_unit_repairs_the_venv_before_each_start() -> None:
    """The worker's exit above heals only if a start brings the venv back to the lockfile."""
    unit = (UNITS / "autodev-worker.service").read_text()
    pre = [line for line in unit.splitlines() if line.startswith("ExecStartPre=")]
    assert pre and "uv sync" in pre[0] and "--frozen" in pre[0] and "--extra qa" in pre[0]
    assert pre[0].startswith("ExecStartPre=-")  # a failed sync must not keep the worker down
    assert "Restart=always" in unit


@pytest.mark.parametrize("key", ["UV_CACHE_DIR", "UV_PYTHON_INSTALL_DIR"])
def test_shared_uv_directories_stay(key: str) -> None:
    env = {key: "/x", "PATH": "/usr/bin"}
    ownenv.detach(env, prefix="/opt/autodev/.venv")
    assert env[key] == "/x"
