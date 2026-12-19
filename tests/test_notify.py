"""Owner notifications: what goes into the Telegram messages."""

from __future__ import annotations

import uuid
from unittest.mock import AsyncMock

import pytest

from autodev import notify
from autodev.core.models import Task
from autodev.worker import qa


@pytest.fixture
def sent(monkeypatch) -> AsyncMock:
    send = AsyncMock()
    monkeypatch.setattr(notify, "_send", send)
    return send


def task(**metadata) -> Task:
    return Task(id=uuid.uuid4(), ticket_number=7, title="Поиск", summary="Добавил поиск", metadata_=metadata)


async def test_on_stage_sends_test_plan_as_separate_message(sent) -> None:
    await notify.on_stage(task(test_plan=["Открой /users", "Введи <ann>"]), None, screenshot=b"png")

    assert sent.await_count == 2
    assert sent.await_args_list[0].kwargs["photo"] == b"png"
    plan = sent.await_args_list[1].args[0]
    assert "Как проверить #7" in plan and "1. Открой /users\n2. Введи &lt;ann&gt;" in plan
    button = sent.await_args_list[1].kwargs["reply_markup"]["inline_keyboard"][0][0]
    assert button["callback_data"].startswith("ok:")


async def test_on_stage_without_plan_or_with_broken_qa_sends_one_message(sent) -> None:
    await notify.on_stage(task(), None)
    broken = qa.QAResult(pages=[qa.PageResult(url="https://x/", status=500, problems=["HTTP 500"])])
    await notify.on_stage(task(test_plan=["Открой /users"]), None, qa=broken)

    assert sent.await_count == 2  # one per call


async def test_follow_up_on_stage_sends_the_main_task_plan(sent) -> None:
    main = Task(id=uuid.uuid4(), ticket_number=3, title="Экран", metadata_={"test_plan": ["Открой stage", "Фильтр"]})
    child = task(root_plan={"base": [], "plan": ["свой"]})
    await notify.on_stage(child, None, main=main)

    assert "доработка к" in sent.await_args_list[0].args[0] and "#3 Экран" in sent.await_args_list[0].args[0]
    plan = sent.await_args_list[1].args[0]
    assert "Как проверить #3" in plan and "2. Фильтр" in plan
    button = sent.await_args_list[1].kwargs["reply_markup"]["inline_keyboard"][0][0]
    assert button["callback_data"] == f"ok:{main.id}"


def test_summary_markdown_becomes_telegram_html():
    assert notify._markdown("**Ключевые решения** <x> `a<b`") == "<b>Ключевые решения</b> &lt;x&gt; <code>a&lt;b</code>"


async def test_accepted_says_what_the_pm_found(sent) -> None:
    ok = task(test_plan=["Открой stage"], acceptance={"state": "accepted", "summary": "Прошёл план <без> ошибок"})
    await notify.accepted(ok, None, screenshot=b"png")
    text = sent.await_args_list[0].args[0]
    assert text.startswith("✅") and "PM проверил и принял" in text and "&lt;без&gt;" in text
    assert sent.await_args_list[0].kwargs["photo"] == b"png" and sent.await_count == 2  # and the plan

    sent.reset_mock()
    left = {"state": "concerns", "fixes": 2, "summary": "Почти", "issues": ["Иконка ±"]}
    await notify.accepted(task(acceptance=left), None)
    text = sent.await_args.args[0]
    assert text.startswith("⚠️") and "после 2 доработок" in text and "• Иконка ±" in text


async def test_with_the_autopilot_on_only_releases_are_announced(sent) -> None:
    from autodev.core.models import Project, Release

    project = Project(id="shop", name="Shop", repos=[], autopilot=3)
    t = task(test_plan=["Открой /users"])
    t.project = project
    await notify.on_stage(t, project)
    await notify.accepted(t, project)
    await notify.failed(t, "boom")
    await notify.blocked(t, "нужен ключ")
    await notify.scouted(project, [t], "нашёл")
    assert sent.await_count == 0

    release = Release(version="2026.12.12-1", created_by="autopilot", changelog="- **Поиск** — по имени")
    await notify.released(release, project, [t])
    assert sent.await_count == 1 and "<b>Поиск</b> — по имени" in sent.await_args.args[0]

    project.autopilot = 0
    await notify.failed(t, "boom")
    assert sent.await_count == 2


async def test_the_storyboard_reaches_the_owner_with_the_autopilot_on(sent, monkeypatch) -> None:
    from autodev.core.models import Project

    monkeypatch.setenv("AUTODEV_PUBLIC_URL", "https://autodev.test")
    notify.get_settings.cache_clear()
    project = Project(id="shop", name="Shop", repos=[], autopilot=3)
    board = {
        "release": "1.3.0",
        "scenarios": [
            {"name": "Купить", "verdict": "ok", "note": "", "steps": []},
            {"name": "Вернуть <товар>", "verdict": "gaps", "note": "Нет кнопки возврата", "steps": []},
        ],
    }
    await notify.storyboard(project, board, b"png")
    text = sent.await_args.args[0]
    assert "главные сценарии после 1.3.0" in text
    assert "✅ Купить\n⚠️ Вернуть &lt;товар&gt; — Нет кнопки возврата" in text
    assert 'href="https://autodev.test/projects/shop"' in text
    assert sent.await_args.kwargs["photo"] == b"png"
    notify.get_settings.cache_clear()
