"""Which model and effort each agent gets (autodev/claude_models.py)."""

from __future__ import annotations

from types import SimpleNamespace

from autodev import claude_models
from autodev.core.config import Settings


def _task(**metadata):
    return SimpleNamespace(metadata_=metadata, model=metadata.get("model"), effort=metadata.get("effort"))


def test_the_pm_rating_picks_the_developer_tier() -> None:
    picks = claude_models.merged(None)
    settings = Settings()
    assert claude_models.choose(picks, "developer", settings, _task(complexity="simple")) == (
        "claude-opus-5-6",
        "medium",
    )
    assert claude_models.choose(picks, "developer", settings, _task(complexity="hard")) == ("claude-opus-5-6", "xhigh")
    # no rating (PM off, QA fixes) or junk: the normal tier
    assert claude_models.choose(picks, "developer", settings, _task()) == ("claude-opus-5-6", "medium")
    assert claude_models.choose(picks, "developer", settings, _task(complexity="huge")) == ("claude-opus-5-6", "medium")
    # other roles don't depend on the rating
    assert claude_models.choose(picks, "scout", settings, _task(complexity="hard")) == ("claude-opus-5-6", "medium")


def test_the_owner_picks_win_field_by_field() -> None:
    picks = claude_models.merged({"chat": {"model": "haiku"}, "nope": {"model": "x"}, "pm": "junk"})
    assert "nope" not in picks and picks["pm"] == claude_models.DEFAULTS["pm"]
    settings = Settings()
    assert claude_models.choose(picks, "chat", settings) == ("haiku", "medium")

    project = SimpleNamespace(model="opus", effort=None)
    task = _task(complexity="simple", effort="max")
    assert claude_models.choose(picks, "developer", settings, task, project) == ("opus", "max")


def test_an_emptied_pick_falls_to_the_server_default() -> None:
    picks = claude_models.merged({"scout": {"model": "", "effort": ""}})
    assert claude_models.choose(picks, "scout", Settings()) == (None, None)
    assert claude_models.choose(picks, "scout", Settings(AUTODEV_MODEL="opus")) == ("opus", None)
