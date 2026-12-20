"""Games: projects whose repository is a Godot project.

The owner tries game ideas fast: a paragraph in, a playable prototype on stage, opened in a phone
browser. A game started from scratch gets the template in ``templates/game`` as its first commit —
a Godot project set up for a phone, its Web export, tests and deploy — so the first task builds the
game, not the setup. The template pins Godot (``.godot-version``) and carries the script that
fetches it (``godot.sh``), so the worker, CI and the image all build with one version.

Nothing in a project's settings says it is a game: the repository does (``is_game``), so a Godot
repository connected by hand is treated the same. Agents working on one get the game rules of
``worker/prompts.py``.
"""

from __future__ import annotations

import os
from pathlib import Path

TEMPLATE = Path(__file__).parent / "templates" / "game"
#: What running Godot or the tests leaves in a project; never part of the template.
_GENERATED = {".godot", "build", "addons"}


def is_game(checkout: str | Path) -> bool:
    """True if the repository checked out at *checkout* is a Godot project."""
    return (Path(checkout) / "project.godot").is_file()


def template() -> dict[str, tuple[str, bool]]:
    """The files of a new game's repository: path -> (text, executable)."""
    files = {}
    for path in sorted(TEMPLATE.rglob("*")):
        relative = path.relative_to(TEMPLATE)
        if path.is_file() and not _GENERATED.intersection(relative.parts):
            files[relative.as_posix()] = (path.read_text(encoding="utf-8"), os.access(path, os.X_OK))
    return files
