"""The autopilot's turn in the scout loop: ship a ready batch to prod (see :mod:`autodev.autopilot`).

It runs right before the scout picks a project, so it is paused exactly when the scout is: the
owner's pause, Claude's limit, a pending update. The delivery loop then merges the release as
any other and counts it down.
"""

from __future__ import annotations

import logging

import httpx
from sqlalchemy import select

from autodev import autopilot, notify
from autodev.core.models import Project, TaskStatus
from autodev.release import ReleaseError, start_release
from autodev.worker.context import WorkerContext

logger = logging.getLogger(__name__)

CANCELLED_REASON = "Автопилот: задача скаута не получилась, релиз ушёл без неё (можно повторить)"
APPROVED_REASON = "Автопилот: предложение скаута взято в работу"


async def tick(ctx: WorkerContext) -> None:
    async with ctx.session_factory() as session:
        rows = await session.execute(select(Project).where(Project.enabled, Project.autopilot > 0))
        projects = list(rows.scalars())
        due = [(p, await autopilot.ready(session, p), await autopilot.stuck(session, p)) for p in projects]
    for project, _, _ in due:
        await _adopt_proposals(ctx, project.id)
    for project, ready, stuck in due:
        if ready or stuck:
            await _drop_failed_findings(ctx, project.id)
        if ready:
            await _release(ctx, project.id)


async def _adopt_proposals(ctx: WorkerContext, project_id: str) -> None:
    """Proposals left from before the autopilot: nobody decides them now, yet the scout and the release wait.

    On autopilot the scout files straight to work, so these go the same way.
    """
    async with ctx.session_factory() as session:
        tasks = await autopilot.proposals(session, project_id)
    for task in tasks:
        await ctx.store.transition(
            task.id, TaskStatus.QUEUED, reason=APPROVED_REASON, by=autopilot.AUTHOR, only_from={TaskStatus.PROPOSED}
        )


async def _drop_failed_findings(ctx: WorkerContext, project_id: str) -> None:
    """They'd hold the stage limit forever; cancelled, they stay visible and can be retried."""
    async with ctx.session_factory() as session:
        tasks = await autopilot.failed_findings(session, project_id)
    for task in tasks:
        await ctx.store.transition(
            task.id, TaskStatus.CANCELLED, reason=CANCELLED_REASON, by=autopilot.AUTHOR, only_from={TaskStatus.FAILED}
        )


async def _release(ctx: WorkerContext, project_id: str) -> None:
    async with ctx.session_factory() as session, ctx.forge() as forge:
        project = await session.get(Project, project_id, with_for_update=True)
        try:
            release = await start_release(session, forge, project, by=autopilot.AUTHOR)
        except httpx.HTTPError as exc:
            logger.warning("autopilot: release of %s: GitHub error %s, next time", project_id, exc)
            return
        except ReleaseError as exc:
            project.autopilot = 0
            await session.commit()
            await notify.autopilot_stopped(project, f"не получилось начать релиз: {exc}")
            return
    logger.info("autopilot: %s release %s started", project_id, release.version)
