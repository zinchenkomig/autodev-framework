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


def test_session_tmp_is_its_own_and_goes_with_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Whatever a session's tools put into the temporary directory is gone when it ends."""
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    tmp = leftovers.make_tmp()
    env = {**os.environ, **leftovers.env("a1", tmp)}
    assert Path(tmp).parent == tmp_path and Path(tmp).stat().st_mode & 0o1777 == 0o1777
    subprocess.run(["sh", "-c", 'mktemp >/dev/null && mkdir -p "$NODE_COMPILE_CACHE" && echo x > "$TMP/log"'], env=env)
    assert len(list(Path(tmp).iterdir())) == 3
    (tmp_path / "other").mkdir()

    leftovers.remove_tmp(tmp)
    assert [p.name for p in tmp_path.iterdir()] == ["other"]
    leftovers.remove_tmp(str(tmp_path / "other"))  # never anything but a session's directory
    assert (tmp_path / "other").exists()


def test_start_sweeps_what_a_killed_worker_left(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    left = Path(leftovers.make_tmp())
    (left / "pgdata").mkdir()
    for name in ("someone-elses", "ad-518", "autodev512"):  # the names agents give their own directories
        (tmp_path / name).mkdir()
    assert leftovers.sweep_tmp() == 1
    assert sorted(p.name for p in tmp_path.iterdir()) == ["ad-518", "autodev512", "someone-elses"]


async def test_runner_gives_each_run_a_tmp_and_removes_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The run and its wrap-up share one directory; it is gone afterwards, even when the run raises."""
    from autodev.core import claude

    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    runner = claude.ClaudeRunner(str(tmp_path))
    seen: list[str] = []

    async def fake_run(prompt, timeout, resume, on_log, should_cancel):
        options = runner.options()
        seen.append(options.env["TMPDIR"])
        assert Path(options.env["TMPDIR"]).is_dir() and claude.TMP_RULE in options.system_prompt["append"]
        if prompt == "boom":
            raise RuntimeError(prompt)
        return claude.ClaudeResult(ok=False, summary="", session_id="s", timed_out=prompt != runner.wrap_up)

    monkeypatch.setattr(runner, "_run", fake_run)
    assert (await runner.run("work")).timed_out
    assert len(seen) == 2 and seen[0] == seen[1]
    with pytest.raises(RuntimeError):
        await runner.run("boom")
    assert list(tmp_path.iterdir()) == []
