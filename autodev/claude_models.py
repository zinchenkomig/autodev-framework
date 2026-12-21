"""Which Claude model and effort each agent runs on.

Each role has its own pick: the developer by how hard the task is, the code reviewer, the PM
(brief, acceptance, test plans), the scout and the chats. The defaults are in :data:`DEFAULTS`;
the owner changes them in the dashboard's settings (stored in ``settings`` under :data:`SETTING`).

The developer adapts to the task: the PM rates it in its brief (``metadata["complexity"]``:
simple / normal / hard), and the developer runs on that tier. Without a rating (the PM is off,
QA's and the PM's own follow-ups) the task counts as normal.

The owner's explicit pick still wins, field by field: the task's, then the project's, then the
role's, then ``AUTODEV_MODEL`` / ``AUTODEV_EFFORT``; empty means the CLI's default.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Literal

from sqlalchemy import select

from autodev.core.models import Project, Setting, Task

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from autodev.core.config import Settings

Role = Literal["developer", "reviewer", "pm", "scout", "chat"]
Complexity = Literal["simple", "normal", "hard"]

#: Task metadata: the PM's rating of the task.
COMPLEXITY = "complexity"
COMPLEXITIES: tuple[Complexity, ...] = ("simple", "normal", "hard")
#: How the task log and the dashboard name a rating.
LABELS: dict[str, str] = {"simple": "простая", "normal": "обычная", "hard": "сложная"}
#: The ``settings`` row with the owner's picks (JSON: slot → {"model", "effort"}).
SETTING = "claude_models"

#: The exact version, not the ``opus`` alias: what the alias means depends on the CLI bundled with
#: the SDK, which lags behind new models. Change it together with MODELS in dashboard/src/lib/format.ts.
OPUS = "claude-opus-5-6"

#: Slots of the settings: the developer's three tiers, then one per other role.
#: The owner's choice: one model everywhere at medium effort, very high effort only where a hard
#: task's mistake would cost a round.
DEFAULTS: dict[str, dict[str, str]] = {
    "developer:simple": {"model": OPUS, "effort": "medium"},
    "developer:normal": {"model": OPUS, "effort": "medium"},
    "developer:hard": {"model": OPUS, "effort": "xhigh"},
    "reviewer": {"model": OPUS, "effort": "medium"},
    "pm": {"model": OPUS, "effort": "medium"},
    "scout": {"model": OPUS, "effort": "medium"},
    "chat": {"model": OPUS, "effort": "medium"},
}


def complexity(task: Task | None) -> Complexity | None:
    value = (task.metadata_ or {}).get(COMPLEXITY) if task is not None else None
    return value if value in COMPLEXITIES else None


def slot(role: Role, task: Task | None = None) -> str:
    return f"developer:{complexity(task) or 'normal'}" if role == "developer" else role


def merged(saved: dict | None) -> dict[str, dict[str, str]]:
    """The defaults with the owner's picks over them; unknown slots and junk are dropped."""
    picks = {k: dict(v) for k, v in DEFAULTS.items()}
    for key, value in (saved or {}).items():
        if key in picks and isinstance(value, dict):
            for field in ("model", "effort"):
                if isinstance(value.get(field), str):
                    picks[key][field] = value[field].strip()
    return picks


async def load(session: AsyncSession) -> dict[str, dict[str, str]]:
    row = (await session.execute(select(Setting).where(Setting.key == SETTING))).scalar_one_or_none()
    try:
        saved = json.loads(row.value) if row and row.value else None
    except ValueError:
        saved = None
    return merged(saved if isinstance(saved, dict) else None)


def choose(
    picks: dict[str, dict[str, str]],
    role: Role,
    settings: Settings,
    task: Task | None = None,
    project: Project | None = None,
) -> tuple[str | None, str | None]:
    """(model, effort) for one session; None leaves it to the CLI."""
    role_pick = picks.get(slot(role, task), {})
    result = []
    for field in ("model", "effort"):
        owner = [getattr(task, field, None), getattr(project, field, None)]
        result.append(next((v for v in [*owner, role_pick.get(field), getattr(settings, field)] if v), None))
    return result[0], result[1]
