"""The agents' rules: what they share."""

from __future__ import annotations

from pathlib import Path

from autodev import scenarios
from autodev.core.models import Project
from autodev.worker import prompts


def test_everyone_who_shapes_the_interface_works_by_the_same_rules() -> None:
    for rules in (
        prompts.PM_SYSTEM,
        prompts.SYSTEM,
        prompts.REVIEW_SYSTEM,
        prompts.ACCEPT_SYSTEM,
        prompts.SCOUT_SYSTEM,
    ):
        assert prompts.UI_RULES in rules
    for rules in (prompts.PLANNER_SYSTEM, prompts.CHAT_SYSTEM):  # they write no interface
        assert prompts.UI_RULES not in rules


def test_the_owners_scenarios_come_from_the_repository(tmp_path: Path) -> None:
    project = Project(id="shop", name="Shop", idea="Магазин одной кнопки")
    assert "main scenarios" not in "\n".join(prompts._owner_notes(project, str(tmp_path)))
    (tmp_path / scenarios.FILE).write_text("# Сценарии\n\n1. Купить в один тап.\n")
    notes = "\n".join(prompts._owner_notes(project, str(tmp_path)))
    assert "Магазин одной кнопки" in notes
    assert "## The owner's main scenarios (USE_CASES.md in the repository)" in notes
    assert "1. Купить в один тап." in notes
    assert "main scenarios" not in "\n".join(prompts._owner_notes(project))  # no checkout, e.g. a chat


def test_long_scenarios_are_cut_with_a_pointer_to_the_file(tmp_path: Path) -> None:
    (tmp_path / scenarios.FILE).write_text("шаг\n" * scenarios.LIMIT)
    text = scenarios.read(tmp_path)
    assert len(text) < scenarios.LIMIT + 100
    assert text.endswith("the whole file is USE_CASES.md in the repository)")
