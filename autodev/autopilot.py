"""The autopilot: autodev improves a project and ships it to prod on its own, release after release.

``Project.autopilot`` is how many releases it may still ship without the owner (0: off).
While it is on:

- the scout works as in ``auto`` mode, whatever ``Project.scout`` says (:func:`autodev.scout.mode`),
  and doesn't wait the interval between runs: its findings go straight to the developers, and
  proposals left from before it was on are taken into work too (nobody would decide them);
- once a batch is ready (:func:`ready`) the worker starts the release itself (``created_by="autopilot"``).
  The owner's checks are not waited for: that is what the owner asked for;
- a release it started that reaches prod counts down. One that fails on stage's red checks (after
  they were run once more) leaves it on: delivery files a task to fix them, and the next release
  goes once that lands. Any other failure turns it off (:func:`after_release`) and the owner hears why.

Everything stops while the worker is paused — by the owner or by Claude's subscription limit — so
it goes on exactly while there are resources. Every release becomes a version the owner can open
side by side (:mod:`autodev.versions`).
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from autodev import pm, scout
from autodev.core.models import OPEN_STATUSES, Project, Release, ReleaseStatus, Task, TaskStatus

#: ``Release.created_by`` of the releases it starts.
AUTHOR = "autopilot"


async def ready(session: AsyncSession, project: Project) -> bool:
    """A batch is ready to go to prod.

    Nothing is on its way to stage (follow-ups included) or waits for a decision, the PM checks
    nothing, no release is going, and something is on stage. And either the stage limit is full
    or the scout's last pass found nothing more to do.
    """
    if project.autopilot <= 0 or not project.enabled or project.repo() is None or scout.active(project):
        return False
    pending = await session.scalar(
        select(Release.id).where(Release.project_id == project.id, Release.status == ReleaseStatus.PENDING)
    )
    if pending is not None:
        return False
    if await scout.count(session, project.id, {*OPEN_STATUSES, TaskStatus.PROPOSED}):
        return False
    if await pm.checking(session, project.id) or not await scout.count(session, project.id, {TaskStatus.ON_STAGE}):
        return False
    last = scout.last_run(project)
    return await scout.room(session, project) == 0 or (last.get("state") == scout.DONE and last.get("found") == 0)


async def stuck(session: AsyncSession, project: Project) -> bool:
    """Nothing to release, and the scout's own failed tasks fill the limit: it would wait forever."""
    if project.autopilot <= 0 or not project.enabled or await scout.room(session, project) > 0:
        return False
    return not await scout.count(session, project.id, {*scout.COUNTED})  # all of the load is failed tasks


async def proposals(session: AsyncSession, project_id: str) -> list[Task]:
    """Findings still waiting for the owner's decision, left from before the autopilot was on."""
    rows = await session.execute(select(Task).where(Task.project_id == project_id, Task.status == TaskStatus.PROPOSED))
    return list(rows.scalars())


async def failed_findings(session: AsyncSession, project_id: str) -> list[Task]:
    """The scout's tasks that failed: nobody will look at them, yet they count under the limit."""
    rows = await session.execute(
        select(Task).where(
            Task.project_id == project_id, Task.status == TaskStatus.FAILED, Task.created_by == scout.AUTHOR
        )
    )
    return list(rows.scalars())


def after_release(project: Project, release: Release, fixable: bool = False) -> None:
    """Count down a release the autopilot shipped; one that failed switches it off (the caller commits).

    *fixable*: it failed on red checks, and a task to fix them is filed: the autopilot carries on.
    """
    if release.created_by != AUTHOR:
        return
    if release.status == ReleaseStatus.DEPLOYED:
        project.autopilot = max(0, project.autopilot - 1)
    elif release.status == ReleaseStatus.FAILED and not fixable:
        project.autopilot = 0
