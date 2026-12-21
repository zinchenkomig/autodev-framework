"""Processes an agent's session leaves behind."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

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


@pytest.fixture
def fake_docker(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A `docker` that records its calls and answers `ps` with two container ids."""
    calls = tmp_path / "calls"
    real = tmp_path / "real"
    real.mkdir()
    (real / "docker").write_text(f'#!/bin/sh\necho "$@" >> {calls}\n[ "$1" = ps ] && echo c1 && echo c2\nexit 0\n')
    (real / "docker").chmod(0o755)
    monkeypatch.setenv("PATH", f"{real}{os.pathsep}{os.environ['PATH']}")
    return calls


def test_session_containers_carry_its_mark(fake_docker: Path) -> None:
    """The daemon starts containers, so the mark must travel as a label; `rm` takes volumes along."""
    env = {**os.environ, **leftovers.env("a1")}
    assert env["COMPOSE_PROJECT_NAME"] == "autodev-a1"
    for args in (["run", "-d", "postgres:16"], ["container", "create", "x"], ["rm", "-f", "pg"], ["ps", "-a"]):
        subprocess.run(["docker", *args], env=env, check=True, capture_output=True)
    assert fake_docker.read_text().splitlines() == [
        "run --label autodev.session=a1 -d postgres:16",
        "create --label autodev.session=a1 x",
        "rm -v -f pg",
        "ps -a",
    ]


async def test_removes_the_session_containers_with_volumes(fake_docker: Path) -> None:
    await leftovers.kill("a1")
    assert fake_docker.read_text().splitlines() == [
        "ps -aq --filter label=autodev.session=a1",
        "ps -aq --filter label=com.docker.compose.project=autodev-a1",
        "rm -f -v c1 c2",
    ]


async def test_no_docker_is_fine(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    await leftovers.kill("a1")
