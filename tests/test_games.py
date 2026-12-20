"""The game template: what a new game's repository starts with."""

from __future__ import annotations

import json
import re
import shutil
import subprocess

import pytest

from autodev import games


def test_template_is_a_godot_project_that_fits_the_deploy_contract() -> None:
    files = games.template()
    assert {
        "project.godot",
        "export_presets.cfg",
        "balance.json",
        "scenes/main.tscn",
        "scripts/game.gd",
        "tests/test_game.gd",
        "tests/.gdignore",
        "Dockerfile",
        "deploy/values.yaml",
        "deploy/nginx.conf.template",
        ".github/workflows/ci.yml",
        "CLAUDE.md",
        "README.md",
        "USE_CASES.md",
        ".gitignore",
    } <= set(files)
    # The scripts run as they are checked out.
    assert [path for path, (_, executable) in files.items() if executable] == ["godot.sh", "run_tests.sh"]
    # The platform's contract (hetzner-gitops charts/project): $PORT, /healthz, /version with the commit.
    nginx = files["deploy/nginx.conf.template"][0]
    assert "listen ${PORT};" in nginx and "/healthz" in nginx and '{"sha": "${GIT_SHA}"}' in nginx
    # AutoDev manages the image workflow itself.
    assert ".github/workflows/image.yml" not in files


def test_template_runs_in_a_phone_browser() -> None:
    files = games.template()
    preset = files["export_presets.cfg"][0]
    # Threads need cross-origin isolation headers, which mobile Safari and plain hosting don't give.
    assert 'platform="Web"' in preset and "variant/thread_support=false" in preset
    project = files["project.godot"][0]
    assert "window/handheld/orientation=1" in project  # portrait
    assert 'window/stretch/mode="canvas_items"' in project and 'window/stretch/aspect="expand"' in project
    assert "pointing/emulate_touch_from_mouse=true" in project
    # The project's feature tag follows the pinned Godot.
    version = files[".godot-version"][0].strip()
    assert re.fullmatch(r"4\.\d+(\.\d+)?", version)
    assert f'"{".".join(version.split(".")[:2])}"' in project
    assert json.loads(files["balance.json"][0])


def test_template_leaves_out_what_godot_generates(tmp_path, monkeypatch) -> None:
    (tmp_path / ".godot").mkdir()
    (tmp_path / ".godot" / "cache.bin").write_text("x")
    (tmp_path / "addons" / "gut").mkdir(parents=True)
    (tmp_path / "addons" / "gut" / "gut.gd").write_text("x")
    (tmp_path / "project.godot").write_text("x")
    monkeypatch.setattr(games, "TEMPLATE", tmp_path)
    assert set(games.template()) == {"project.godot"}


@pytest.mark.skipif(shutil.which("docker") is None, reason="needs docker")
def test_template_builds() -> None:
    """What a new game's own CI runs: its tests and the Web export, with the pinned Godot.
    A template that stopped building would break every game created from it."""
    build = subprocess.run(["docker", "build", "-q", str(games.TEMPLATE)], capture_output=True, text=True, timeout=900)
    assert build.returncode == 0, build.stderr[-3000:]
