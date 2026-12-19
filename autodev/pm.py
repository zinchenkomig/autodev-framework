"""The PM: thinks a task through as the owner would, before the developer starts.

The owner sends raw thoughts from a phone. Without a PM the developer turns them
straight into code, and the product questions (what exactly it means, edge cases,
where it lives in the UI, does the label match the behaviour) reach the owner only
on stage. The PM answers them first and writes a brief the developer follows
(``metadata["brief"]``), shown on the task page.

When the main task (with all its follow-ups) lands on stage, the PM also tests
it before the owner is called (``metadata["acceptance"]``, :mod:`autodev.worker.acceptor`):
in a phone-sized browser it first looks for the way as a user without instructions,
then walks the test plan and tries to break the change, and sends back a follow-up
with what it found, at most ``MAX_FIXES`` times; then the owner gets the task with its verdict.

When the owner corrects a task (a follow-up), the PM also says whether the correction is a rule of
their taste for every task, not only this one (``metadata["principle"]``: {"text", "state": proposed |
remembered | declined}). The owner remembers it with one tap, into the project's principles, so the
next tasks don't need the same correction.

Each costs a Claude session and some minutes, so the PM can be switched off: per project
(``Project.pm``, the default for new tasks) and per task (``metadata["pm"]``) —
for obvious tasks, or when the owner wants to decide everything themselves.
Follow-ups inherit their main task's choice.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import String, cast, select
from sqlalchemy.ext.asyncio import AsyncSession

from autodev import scout
from autodev.core.models import MERGED_STATUSES, Chat, ChatMessage, Project, Task, TaskStatus

#: Task metadata: whether the PM works on the task (absent: the project's default).
KEY = "pm"
#: Task metadata: the PM's brief for the developer (Markdown).
BRIEF = "brief"
#: Task metadata: a rule of the owner's taste the PM read in their correction, for them to remember.
PRINCIPLE = "principle"
#: ``created_by`` of the follow-ups the owner asked for: from the task page and from a chat.
OWNER_FOLLOW_UPS = ("feedback", "chat")


def enabled(task: Task) -> bool:
    value = (task.metadata_ or {}).get(KEY)
    if isinstance(value, bool):
        return value
    return task.project.pm if task.project is not None else True


def brief(task: Task) -> str | None:
    value = (task.metadata_ or {}).get(BRIEF)
    return value if isinstance(value, str) and value.strip() else None


def principle(task: Task) -> dict | None:
    value = (task.metadata_ or {}).get(PRINCIPLE)
    return value if isinstance(value, dict) and value.get("text") else None


def remember(project: Project, text: str) -> None:
    """Add a principle to the project's: every agent reads them from the next task on."""
    project.principles = f"{(project.principles or '').rstrip()}\n- {' '.join(text.split())}".strip()


async def history(session: AsyncSession, project_id: str, limit: int = 25) -> list[str]:
    """What the owner corrected and asked about lately in the project, oldest first.

    The PM reads it to ask the questions the owner would: it's the owner's taste in practice.
    """
    items: list[tuple[datetime, str]] = []
    follow_ups = await session.execute(
        select(Task.created_at, Task.title, Task.description)
        .where(Task.project_id == project_id, Task.created_by.in_(OWNER_FOLLOW_UPS))
        .order_by(Task.created_at.desc())
        .limit(limit)
    )
    for created_at, title, description in follow_ups.all():
        asked = (description or "").split("\n\n---\n")[0].strip()
        items.append((created_at, f"Asked for a change to «{title.removesuffix(' — доработка')}»: {_flat(asked)}"))
    questions = await session.execute(
        select(ChatMessage.created_at, ChatMessage.text, Chat.title)
        .join(Chat, Chat.id == ChatMessage.chat_id)
        .where(Chat.project_id == project_id, ChatMessage.role == "user")
        .order_by(ChatMessage.created_at.desc())
        .limit(limit)
    )
    for created_at, text, title in questions.all():
        items.append((created_at, f"Asked in the chat about «{title}»: {_flat(text)}"))
    declined = await session.execute(
        select(Task)
        .where(Task.project_id == project_id, Task.created_by == scout.AUTHOR, Task.status == TaskStatus.CANCELLED)
        .order_by(Task.status_changed_at.desc())
        .limit(limit)
    )
    for task in declined.scalars():
        reason = scout.rejected(task)
        if reason is not None:
            why = f": {_flat(reason)}" if reason else ""
            items.append((task.status_changed_at, f"Rejected the scout's proposal «{task.title}»{why}"))
    items.sort(key=lambda item: item[0])
    return [text for _, text in items[-limit:]]


def _flat(text: str, limit: int = 500) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


# ---------------------------------------------------------------------------
# Acceptance: the PM checks the main task on stage before the owner is called
# ---------------------------------------------------------------------------

#: Main task metadata: {"state", "fixes", "summary", "issues", "fix_task", "at"}.
ACCEPTANCE = "acceptance"
#: The PM is checking stage now / waits for its own follow-up to land.
CHECKING, FIXING = "checking", "fixing"
#: Done: the PM accepted it / issues remain after its fix rounds / it couldn't check.
ACCEPTED, CONCERNS, FAILED = "accepted", "concerns", "failed"
#: The owner isn't called while the PM still works on it.
IN_PROGRESS = frozenset({CHECKING, FIXING})
#: Follow-ups the PM may send before it hands the task to the owner as it is.
MAX_FIXES = 3
#: ``created_by`` of the PM's follow-ups.
PM_AUTHOR = "pm"


def acceptance(task: Task) -> dict | None:
    value = (task.metadata_ or {}).get(ACCEPTANCE)
    return value if isinstance(value, dict) else None


#: Main task metadata: whose change landed while other follow-ups of the task were still open.
#: The PM's check starts once none is — they landed, or failed and won't.
HELD = "acceptance_held"


def hold_acceptance(metadata: dict, by: str | None) -> None:
    """A change created by *by* reached stage, but the PM waits for the task's open follow-ups."""
    metadata[HELD] = by if metadata.get(HELD, by) == by else "several"


def start_acceptance(metadata: dict, by: str | None) -> None:
    """A change created by *by* (the main task or a follow-up) reached stage: the PM checks the whole again.

    Its own follow-ups count toward MAX_FIXES; anything else (the owner's follow-up, a QA fix after
    the owner's change…), also among the changes it waited for, starts the count over.
    """
    previous = metadata.get(ACCEPTANCE) if isinstance(metadata.get(ACCEPTANCE), dict) else {}
    own = by == metadata.pop(HELD, by) == PM_AUTHOR and previous.get("state") == FIXING
    metadata[ACCEPTANCE] = {"state": CHECKING, "fixes": previous.get("fixes", 0) if own else 0, "at": _now()}


def finish_acceptance(metadata: dict, state: str, **fields) -> None:
    current = metadata.get(ACCEPTANCE) if isinstance(metadata.get(ACCEPTANCE), dict) else {}
    metadata[ACCEPTANCE] = {**current, **fields, "state": state, "at": _now()}


def _now() -> str:
    return datetime.now(UTC).isoformat()


async def checking(session: AsyncSession, project_id: str) -> bool:
    """The PM is walking a task of the project on stage: what it finds comes first."""
    rows = await session.execute(
        select(Task).where(
            Task.project_id == project_id,
            Task.parent_id.is_(None),
            Task.status.in_(MERGED_STATUSES),
            cast(Task.metadata_, String).like(f'%"{CHECKING}"%'),
        )
    )
    return any((acceptance(t) or {}).get("state") == CHECKING for t in rows.scalars())
