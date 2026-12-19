"""Owner notifications (Telegram). Never raise: a failed notification must not break the pipeline.

While a project's autopilot is on, its tasks go to prod without the owner, so their messages
(on stage, the PM's verdict, failed, blocked, what the scout took) stay quiet: the owner hears
about each release, with its changelog, and about whatever stops the autopilot.
"""

from __future__ import annotations

import html
import logging
import re

from autodev.core.config import get_settings
from autodev.core.models import Project, Release, Task

logger = logging.getLogger(__name__)


def _task_link(task: Task) -> str:
    title = html.escape(f"#{task.ticket_number} {task.title}")
    base = get_settings().public_url.rstrip("/")
    return f'<a href="{base}/tasks/{task.id}">{title}</a>' if base else f"<b>{title}</b>"


async def _send(text: str, photo: bytes | None = None, reply_markup: dict | None = None) -> None:
    try:
        from autodev.integrations.telegram_bot import notify_owner

        await notify_owner(text, photo=photo, reply_markup=reply_markup)
    except Exception:
        logger.exception("notification failed")


def _quiet(project: Project | None) -> bool:
    return project is not None and project.autopilot > 0


def _markdown(text: str) -> str:
    """The agent's light Markdown as Telegram HTML: **bold** and `code`, the rest escaped."""
    text = html.escape(text)
    text = re.sub(r"\*\*([^*\n]+)\*\*", r"<b>\1</b>", text)
    return re.sub(r"`([^`\n]+)`", r"<code>\1</code>", text)


def test_plan_text(task: Task) -> str:
    plan = (task.metadata_ or {}).get("test_plan") or []
    steps = "\n".join(f"{i}. {html.escape(step[:400])}" for i, step in enumerate(plan, 1))
    return f"🧪 <b>Как проверить #{task.ticket_number}</b>\n\n{steps}"[:3900]


async def on_stage(
    task: Task, project: Project | None, qa=None, screenshot: bytes | None = None, main: Task | None = None
) -> None:
    """*main*: the main task of a follow-up/part — the owner checks that one, by its (updated) plan."""
    if _quiet(project or task.project):
        return
    broken = qa is not None and not qa.ok
    text = f"{'⚠️' if broken else '✅'} {_task_link(task)} на stage"
    if main is not None:
        text += f"\n↳ доработка к {_task_link(main)}"
    if project and project.stage_url:
        text += f'\n🌐 <a href="{html.escape(project.stage_url)}">{html.escape(project.stage_url)}</a>'
    if broken:
        problems = "\n".join(f"• {html.escape(p[:200])}" for p in qa.problems[:5])
        text += f"\n\n<b>QA нашёл проблемы</b> — поставил задачу на исправление:\n{problems}"
    elif task.summary:
        text += f"\n\n{_markdown(task.summary[:600])}"
    if task.pr_url:
        text += f'\n\n<a href="{html.escape(task.pr_url)}">PR</a>'
    await _send(text, photo=screenshot)
    checked = main or task
    if (checked.metadata_ or {}).get("test_plan") and not broken:
        button = {"text": "✅ Проверено", "callback_data": f"ok:{checked.id}"}
        await _send(test_plan_text(checked), reply_markup={"inline_keyboard": [[button]]})


async def accepted(main: Task, project: Project | None, screenshot: bytes | None = None) -> None:
    """The PM finished with *main* on stage: the owner's turn, with what the PM found."""
    from autodev import pm

    if _quiet(project or main.project):
        return
    result = pm.acceptance(main) or {}
    state = result.get("state")
    head = {pm.ACCEPTED: "✅", pm.CONCERNS: "⚠️"}.get(state, "✅")
    text = f"{head} {_task_link(main)} на stage"
    if project and project.stage_url:
        text += f'\n🌐 <a href="{html.escape(project.stage_url)}">{html.escape(project.stage_url)}</a>'
    if state == pm.ACCEPTED:
        text += "\n\n🕵️ <b>PM проверил и принял</b>"
    elif state == pm.CONCERNS:
        text += f"\n\n🕵️ <b>PM: замечания остались после {result.get('fixes', 0)} доработок</b>"
    if result.get("summary"):
        text += f"\n{html.escape(result['summary'][:700])}"
    if state == pm.CONCERNS and result.get("issues"):
        text += "\n" + "\n".join(f"• {html.escape(i[:200])}" for i in result["issues"][:6])
    await _send(text, photo=screenshot)
    if (main.metadata_ or {}).get("test_plan"):
        button = {"text": "✅ Проверено", "callback_data": f"ok:{main.id}"}
        await _send(test_plan_text(main), reply_markup={"inline_keyboard": [[button]]})


async def scouted(project: Project, tasks: list[Task], summary: str) -> None:
    """The scout sent *tasks* straight to the queue."""
    if _quiet(project):
        return
    text = f"🔭 Скаут взял в работу: <b>{html.escape(project.name)}</b>"
    if summary:
        text += f"\n\n{html.escape(summary[:500])}"
    await _send(text + "\n\n" + "\n".join(f"• {_task_link(t)}" for t in tasks))


async def proposals(project: Project, tasks: list[Task], summary: str) -> None:
    """The scout's batch of proposals is ready: the owner takes or rejects each."""
    text = f"🔭 Скаут собрал предложения: <b>{html.escape(project.name)}</b> — {len(tasks)}"
    if summary:
        text += f"\n\n{html.escape(summary[:500])}"
    lines = "\n".join(f"• {_task_link(t)}" for t in tasks[:30])
    await _send(f"{text}\n\n{lines}\n\nРешите по каждому: «В работу» или «Отклонить».")


async def failed(task: Task, reason: str) -> None:
    if _quiet(task.project):
        return
    text = f"❌ {_task_link(task)}\n\n<pre>{html.escape(reason[:800])}</pre>"
    if task.pr_url:
        text += f'\n<a href="{html.escape(task.pr_url)}">PR</a>'
    await _send(text)


async def actions_refused(repo: str, reason: str) -> None:
    """GitHub Actions doesn't start jobs: only the owner can settle the bill."""
    await _send(
        f"💳 GitHub не запускает проверки в <b>{html.escape(repo)}</b>\n\n{html.escape(reason[:500])}\n\n"
        "Проверьте оплату и лимит: github.com/settings/billing. Задачи подождут: я сам перезапущу проверки, "
        "когда GitHub снова начнёт их выполнять."
    )


async def blocked(task: Task, reason: str) -> None:
    if _quiet(task.project):
        return
    await _send(f"🤔 {_task_link(task)} — агенту нужна помощь\n\n{html.escape(reason[:1000])}")


async def released(release: Release, project: Project, tasks: list[Task]) -> None:
    if release.changelog:
        lines = _markdown(release.changelog[:2500])
    else:
        lines = "\n".join(f"• {html.escape(f'#{t.ticket_number} {t.title}')}" for t in tasks[:30])
    text = f"🚀 <b>{html.escape(project.name)}</b> {html.escape(release.version)} в проде\n\n{lines}"
    if release.created_by == "autopilot":
        text += (
            f"\n\n🤖 Автопилот: осталось релизов — {project.autopilot}"
            if project.autopilot
            else "\n\n🤖 Автопилот выключен: релизов больше не осталось"
        )
    await _send(text)


async def storyboard(project: Project, board: dict, cover: bytes | None) -> None:
    """The main scenarios as the scout walked them, after a release: sent with the autopilot on too."""
    after = f" после {html.escape(board['release'])}" if board.get("release") else ""
    lines = []
    for scenario in board["scenarios"]:
        line = f"{'✅' if scenario['verdict'] == 'ok' else '⚠️'} {html.escape(scenario['name'])}"
        if scenario["verdict"] != "ok" and scenario["note"]:
            line += f" — {html.escape(scenario['note'][:300])}"
        lines.append(line)
    base = get_settings().public_url.rstrip("/")
    link = f'\n\n<a href="{base}/projects/{project.id}">Все шаги со скриншотами</a>' if base else ""
    text = f"📸 <b>{html.escape(project.name)}</b>: главные сценарии{after}\n\n" + "\n".join(lines) + link
    await _send(text[:3900], photo=cover)


async def release_failed(
    release: Release, project: Project, reason: str, autopilot_stopped: bool = False, fix: Task | None = None
) -> None:
    text = (
        f"⚠️ Релиз <b>{html.escape(project.name)}</b> {html.escape(release.version)} застрял\n\n"
        f"<pre>{html.escape(reason[:800])}</pre>"
    )
    if fix is not None:
        text += f"\n\n🛠 Чиню: {_task_link(fix)}"
        if _quiet(project):
            text += " — автопилот выпустит релиз, когда исправление дойдёт до stage."
    if autopilot_stopped:
        text += "\n\n🤖 Автопилот выключен: разберитесь с релизом и включите его снова на странице проекта."
    await _send(text)


async def autopilot_stopped(project: Project, reason: str) -> None:
    await _send(
        f"🤖 Автопилот <b>{html.escape(project.name)}</b> выключен: {html.escape(reason[:800])}\n\n"
        "Включить снова — на странице проекта."
    )
