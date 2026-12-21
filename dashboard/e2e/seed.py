"""Fill a sandbox database with tasks in every state, to look at the dashboard and to run smoke.py.

    DATABASE_URL=postgresql+asyncpg://autodev:autodev@localhost:5432/autodev_ui \
        uv run --with pillow python dashboard/e2e/seed.py

It empties the tables first, so it only runs on a database whose name ends with ``_ui`` or ``_test``.
Start the API on the same database with ``AUTODEV_ROLE=api``: without a worker nothing runs the tasks.
"""

import asyncio
import io
import os
import sys
import uuid
from datetime import UTC, datetime, timedelta

from PIL import Image, ImageDraw
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from autodev.core.models import (
    Agent,
    AgentLog,
    Chat,
    ChatMessage,
    Project,
    Release,
    ScenarioShot,
    Task,
    TaskArtifact,
)

URL = os.environ.get("DATABASE_URL", "")
NOW = datetime.now(UTC)
TABLES = "projects, scenario_shots, tasks, agents, agent_logs, task_artifacts, releases, chats, chat_messages, task_transitions"

PLAN = [
    "Откройте https://words.stage.example.com и войдите как demo@example.com.",
    "На главной нажмите «Учить» — откроется карточка со словом, под ней кнопки «Знаю» и «Не знаю».",
    "Нажмите «Не знаю» — карточка перевернётся и покажет перевод, слово вернётся в колоду через 3 карточки.",
    "Пройдите 10 карточек — появится экран «Готово на сегодня» со счётом.",
    "Обновите страницу посреди сессии — прогресс сохранится, вы вернётесь к той же карточке.",
    "Откройте «Списки» → «Добавить список», вставьте 5 слов через запятую и сохраните — список появится первым.",
]

SUMMARY = """Добавил режим повторения по интервалам.

- **Колода на сегодня** собирается из слов, срок повторения которых подошёл; новых не больше 10 в день.
- Ответ «Не знаю» возвращает слово в ту же сессию через 3 карточки.
- Прогресс сессии хранится на сервере, перезагрузка страницы его не теряет.

Тесты: `tests/test_review.py` (12), e2e-сценарий сессии."""

BRIEF = """## Что нужно
Пользователь учит слова по 5 минут в день. Сейчас карточки идут подряд, без повторения забытых.

## Решения
- Интервалы: 1, 3, 7, 16 дней. Ошибка сбрасывает интервал.
- Кнопки называются «Знаю» и «Не знаю» — как на главной.
- Экран «Готово на сегодня» — тот же, что уже есть, только со счётом.

## Крайние случаи
- Пустая колода: показываем «На сегодня всё» и ссылку на списки."""

ACCEPTED = (
    "Нашёл режим с главной без подсказок, прошёл сессию до конца. Перезагрузка посреди сессии прогресс не теряет."
)
CI_ERROR = (
    "CI красный 3 раза подряд: tests/test_import.py::test_sheets — AssertionError: expected 5 rows, got 0. "
    "Не хватает секрета GOOGLE_API_KEY на stage."
)
PROPOSALS = [
    ("На экране «Списки» нет способа вернуться на главную", "ux", "Открыл /lists с телефона: кнопки «Назад» нет."),
    ("Убрать выбор языка интерфейса: он один", "simplify", "В настройках селект с одним вариантом «Русский»."),
    ("Сессия без единого слова: нет теста", "tests", "tests/test_review.py не покрывает пустую колоду."),
]
LIVE_LOG = [
    ("transition", "queued → in_progress", None),
    ("info", "PM: читаю задачу и код карточки", None),
    ("info", "PM: ТЗ готово", "Тап по слову произносит его; повторный тап — ещё раз."),
    ("info", "Read src/components/Card.tsx", None),
    ("info", "Нашёл, где рисуется слово: Card.tsx, добавляю обработчик тапа", None),
    ("info", "Edit src/components/Card.tsx", "+ onClick={() => speak(word)}"),
    ("info", "Run frontend unit tests", "12 passed"),
    ("warning", "speechSynthesis недоступен в headless — проверяю через мок", None),
]
SHOTS = [
    ("https://words.stage.example.com/", "#4f46e5"),
    ("https://words.stage.example.com/review", "#059669"),
    ("PM: сессия повторения", "#d97706"),
    ("PM: готово на сегодня", "#2563eb"),
]


def ago(**kw) -> datetime:
    return NOW - timedelta(**kw)


def iso(**kw) -> str:
    return ago(**kw).isoformat()


def shot(label: str, color: str) -> bytes:
    """A phone-sized picture standing in for a stage screenshot."""
    img = Image.new("RGB", (390, 844), "#f6f7f9")
    draw = ImageDraw.Draw(img)
    draw.rectangle([0, 0, 390, 56], fill=color)
    for i in range(6):
        draw.rounded_rectangle([16, 80 + i * 110, 374, 170 + i * 110], radius=14, fill="#ffffff", outline="#e2e5eb")
    draw.text((20, 20), label, fill="#ffffff")
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def storyboard(session, project: Project) -> dict:
    """The main scenarios as the scout walked them: one holds, one has a gap."""
    walked = [
        (
            "Учить 5 минут в день",
            "ok",
            "",
            ["Главная", "Карточка слова", "Перевод после «Не знаю»", "Готово на сегодня"],
        ),
        (
            "Добавить список и сразу учить",
            "gaps",
            "После сохранения списка нет кнопки «Учить» — приходится возвращаться на главную.",
            ["Списки", "Новый список", "Список сохранён"],
        ),
    ]
    scenarios = []
    for name, verdict, note, captions in walked:
        steps = []
        for caption in captions:
            shot_row = ScenarioShot(id=uuid.uuid4(), project_id=project.id, content=shot(caption, "#2563eb"))
            session.add(shot_row)
            steps.append({"caption": caption, "shot": str(shot_row.id)})
        scenarios.append({"name": name, "verdict": verdict, "note": note, "steps": steps})
    return {"at": iso(hours=3), "release": "2026.12.15-1", "scenarios": scenarios}


class Seeder:
    """Adds tasks with running ticket numbers."""

    def __init__(self, session):
        self.session = session
        self.number = 100

    def task(
        self, project: Project, title: str, status: str, changed: datetime, pr: int | None = None, **fields
    ) -> Task:
        self.number += 1
        repo = project.repos[0]["name"]
        if pr:
            fields |= {"pr_number": pr, "pr_url": f"https://github.com/{repo}/pull/{pr}", "branch": f"autodev/{pr}"}
        fields.setdefault("created_by", "dashboard")
        task = Task(
            id=uuid.uuid4(),
            ticket_number=self.number,
            title=title,
            status=status,
            project_id=project.id,
            repo=repo,
            created_at=changed - timedelta(hours=2),
            status_changed_at=changed,
            metadata_=fields.pop("meta", {}),
            **fields,
        )
        self.session.add(task)
        return task


async def seed(session) -> int:
    words = Project(
        id="words-learner",
        name="Words Learner",
        repos=[{"name": "zm-projects/words-learner"}],
        stage_url="https://words.stage.example.com",
        idea="Учу слова карточками по 5 минут в день: добавил список — и сразу учишь, без настроек.",
        principles="- Подписи совпадают с тем, что происходит\n- Меньше настроек",
        scout="propose",
        scout_run={"state": "done", "at": iso(hours=3), "found": 3, "summary": "Два неудобства и сценарий без тестов."},
    )
    alerter = Project(
        id="alerter",
        name="Great Alerter",
        repos=[{"name": "zinchenkomig/great_alerter"}],
        stage_url="https://staging.alerter.example.com",
        model="claude-opus-5-6",
    )
    notes = Project(id="notes", name="Заметки", repos=[{"name": "zm-projects/notes"}], enabled=False)
    session.add_all([words, alerter, notes])
    await session.flush()
    words.storyboard = storyboard(session, words)
    seeder = Seeder(session)
    add = seeder.task

    # In prod already
    for days, title in enumerate(["Вход по ссылке из письма", "Список слов: импорт из CSV", "Тёмная тема"], 2):
        add(words, title, "released", ago(days=days), pr=40 + days, summary="Сделано.")
    add(alerter, "Фильтр алертов по источнику", "released", ago(days=4), pr=31, summary="Сделано.")

    # On stage: one to check (with a follow-up), one checked, one the PM is still on, one with QA problems
    meta = {
        "brief": BRIEF,
        "test_plan": PLAN,
        "plan_checked": [0, 1],
        "qa": {"ok": True, "problems": [], "skipped": None},
        "acceptance": {"state": "accepted", "summary": ACCEPTED, "fixes": 1, "at": iso(minutes=45)},
        "full_diff": {"url": "https://github.com/zm-projects/words-learner/compare/a...b", "tasks": 2},
    }
    description = (
        "Сейчас карточки идут подряд. Хочу, чтобы забытые слова возвращались чаще.\nКак в Anki, но без настроек."
    )
    main = add(words, "Повторение слов по интервалам", "on_stage", ago(minutes=40), pr=52, meta=meta, summary=SUMMARY)
    main.description = description
    add(
        words,
        "Доработка: кнопки «Знаю»/«Не знаю» крупнее",
        "on_stage",
        ago(minutes=50),
        pr=53,
        parent_id=main.id,
        description=f"Кнопки мелкие, промахиваюсь пальцем.\n\n---\nFollow-up to #{main.ticket_number}",
        summary="Увеличил кнопки до 56px и развёл их по краям.",
    )
    meta = {"test_plan": PLAN[:3], "plan_checked": [0, 1, 2], "verified_at": iso(hours=1)}
    add(words, "Экран «Готово на сегодня»: когда следующая сессия", "on_stage", ago(hours=5), pr=54, meta=meta)
    meta = {"test_plan": PLAN[:4], "acceptance": {"state": "checking", "at": iso(minutes=5)}}
    add(
        words,
        "Поиск по спискам слов",
        "on_stage",
        ago(minutes=6),
        pr=55,
        meta=meta,
        summary="Поле поиска над списками.",
    )
    problems = ["/alerts: console error «Failed to fetch /api/export»"]
    plan = [
        "Откройте https://staging.alerter.example.com/alerts.",
        "Нажмите «Экспорт» у фильтров — скачается alerts.csv.",
    ]
    meta = {"test_plan": plan, "qa": {"ok": False, "problems": problems, "skipped": None}}
    add(alerter, "Экспорт алертов в CSV", "on_stage", ago(hours=9), pr=32, meta=meta, summary="Кнопка «Экспорт».")

    # On their way to stage
    working = add(words, "Озвучка слова по тапу на карточку", "in_progress", ago(minutes=12))
    working.description, working.assigned_to = "Тап по слову — произносит его.", "developer-1"
    add(words, "Статистика за неделю на главной", "ci", ago(minutes=25), pr=56, summary="Блок «За неделю».")
    add(alerter, "Пауза алерта на час", "deploying", ago(minutes=3), pr=33, summary="Кнопка «Отложить на час».")
    add(words, "Удаление списка с подтверждением", "queued", ago(minutes=2))
    add(words, "Перенос слов между списками", "queued", ago(hours=1), priority="high")
    meta = {"fix": {"kind": "feedback"}}
    reminder = add(words, "Напоминание в Telegram, если пропустил день", "queued", ago(minutes=30), pr=57, meta=meta)
    add(notes, "Каркас сервиса заметок", "queued", ago(days=1))

    # The owner's move: a failure and the scout's proposals
    add(words, "Импорт списка из Google Sheets", "failed", ago(hours=2), pr=58, error=CI_ERROR, attempts=3)
    for title, kind, evidence in PROPOSALS:
        meta = {"scout": {"kind": kind, "evidence": evidence}}
        add(words, title, "proposed", ago(hours=3), meta=meta, description=evidence, created_by="scout")

    # Dropped
    add(words, "Анимация переворота карточки", "cancelled", ago(days=3))
    meta = {"scout": {"kind": "feature", "rejected": "Это личный инструмент, соревноваться не с кем"}}
    add(words, "Добавить рейтинг пользователей", "cancelled", ago(days=2), meta=meta, created_by="scout")
    await session.flush()

    # The worker: alive, one of two developers busy
    session.add_all(
        [
            Agent(id="delivery", role="delivery", last_run_at=NOW + timedelta(days=3650)),
            Agent(id="developer", role="developer"),  # the switch that pauses them all
            Agent(id="developer-1", role="developer", status="working", current_task_id=working.id),
            Agent(id="developer-2", role="developer", status="idle"),
        ]
    )
    for i, (level, message, details) in enumerate(LIVE_LOG):
        at = ago(minutes=12 - i)
        session.add(
            AgentLog(
                agent_id="developer-1", task_id=working.id, level=level, message=message, details=details, created_at=at
            )
        )
    for name, color in SHOTS:
        session.add(TaskArtifact(task_id=main.id, kind="screenshot", name=name, content=shot(name, color)))

    pull = {
        "repo": "zm-projects/words-learner",
        "pr_number": 49,
        "pr_url": "https://github.com/zm-projects/words-learner/pull/49",
    }
    session.add_all(
        [
            Release(
                project_id=words.id,
                version="2026.11.25-1",
                status="deployed",
                tasks=[],
                release_notes="- Вход по ссылке из письма\n- Импорт из CSV",
                release_prs=[pull | {"merged": True}],
                tag="v2026-11-25-1",
                sha="3f1c2a9d0b7e4c5a8f6d1e2b3c4a5d6e7f8a9b0c",
                production_deployed_at=ago(days=3),
                created_at=ago(days=3),
            ),
            Release(
                project_id=words.id,
                version="2026.11.20-1",
                status="failed",
                tasks=[],
                error="Проверки на PR stage → main красные",
                created_at=ago(days=8),
            ),
        ]
    )

    # Chats: one that came to a task, one with a proposal waiting, one being answered
    about_project = Chat(subject="project", subject_id=words.id, project_id=words.id, title=words.name)
    about_task = Chat(
        subject="task", subject_id=str(main.id), project_id=words.id, title=f"#{main.ticket_number} {main.title}"
    )
    answering = Chat(
        subject="project", subject_id=alerter.id, project_id=alerter.id, title=alerter.name, state="answering"
    )
    answering.activity = "Читаю great_alerter_backend/alerts.py"
    session.add_all([about_project, about_task, answering])
    await session.flush()
    created = {"action": "new_task", "title": "Напоминание в Telegram, если пропустил день", "state": "applied"}
    result = {"task_id": str(reminder.id), "ticket_number": reminder.ticket_number}
    created |= {"description": "В 20:00, если сессии не было.", "result": result}
    follow_up = {"action": "follow_up", "title": "Показывать на карточке, когда слово вернётся", "state": "pending"}
    follow_up |= {"description": "Под переводом: «вернётся через 3 дня»."}
    messages = [
        (about_project, "user", "Как лучше сделать напоминания, если я пропустил день?", {}),
        (about_project, "assistant", "Проще всего через Telegram-бота: он уже подключён.", {"proposals": [created]}),
        (about_task, "user", "Что значит «срок повторения подошёл»?", {"quote": f"Шаг 2: {PLAN[1]}"}),
        (about_task, "assistant", "У каждого слова есть дата следующего показа.", {"proposals": [follow_up]}),
        (answering, "user", "Почему алерты иногда приходят дважды?", {}),
    ]
    for i, (chat, role, body, extra) in enumerate(messages):
        session.add(ChatMessage(chat_id=chat.id, role=role, text=body, created_at=ago(minutes=30 - i), **extra))
    return seeder.number


async def main() -> None:
    name = make_url(URL).database if URL else ""
    if not (name or "").endswith(("_ui", "_test")):
        sys.exit(f"Refusing to empty {name or 'an unnamed database'}: point DATABASE_URL at a sandbox (…_ui or …_test)")
    engine = create_async_engine(URL)
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        await session.execute(text(f"TRUNCATE {TABLES} CASCADE"))
        last = await seed(session)
        await session.execute(text(f"SELECT setval('task_ticket_seq', {last})"))
        await session.commit()
    await engine.dispose()
    print(f"seeded {last - 100} tasks into {name}")


if __name__ == "__main__":
    asyncio.run(main())
