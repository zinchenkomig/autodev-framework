"""The changelog of a release: its big changes in a few lines, so versions can be told apart.

The release's tasks (main tasks with their follow-ups) are many and small; a PM session with no
tools reads their titles and the developers' summaries and writes 3-7 points of what changed for
a user. Releases get it when they start, earlier releases one by one after. It is kept on
``Release.changelog`` ("" when it couldn't be written, so it isn't tried again), shown in the
project's «Версии», the release's Telegram message and the GitHub release of its tag.
"""

from __future__ import annotations

import logging
import tempfile
import uuid
from typing import Any

import httpx
from sqlalchemy import select

from autodev.core.claude import ClaudeRunner
from autodev.core.models import Project, Release, ReleaseStatus, Task
from autodev.integrations.github import GitHubClient
from autodev.worker import prompts
from autodev.worker.context import WorkerContext

logger = logging.getLogger(__name__)

AGENT = "changelog"
#: Every tool off: everything it needs is in the prompt.
NO_TOOLS = ["Bash", "Read", "Edit", "MultiEdit", "Write", "NotebookEdit", "Glob", "Grep", "WebFetch", "WebSearch"]

SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "changelog": {
            "type": "string",
            "description": "Markdown in Russian: 3-7 bullets «- **Что** — одной фразой, что это даёт», "
            "biggest first; small fixes folded into one last bullet",
        },
    },
    "required": ["changelog"],
}


async def next_request(ctx: WorkerContext) -> uuid.UUID | None:
    """The newest release without a changelog: the one going out now first, then the history."""
    async with ctx.session_factory() as session:
        return await session.scalar(
            select(Release.id)
            .where(Release.changelog.is_(None), Release.status != ReleaseStatus.FAILED, Release.tasks != [])
            .order_by(Release.created_at.desc())
            .limit(1)
        )


async def write(ctx: WorkerContext, release_id: uuid.UUID) -> None:
    async with ctx.session_factory() as session:
        release = await session.get(Release, release_id)
        if release is None:
            return
        project = await session.get(Project, release.project_id) if release.project_id else None
        tasks = list(
            (
                await session.execute(select(Task).where(Task.id.in_(release.tasks)).order_by(Task.ticket_number))
            ).scalars()
        )
    with tempfile.TemporaryDirectory(prefix="changelog-") as cwd:
        runner = ClaudeRunner(
            cwd,
            **await ctx.claude("pm", project=project),
            timeout=10 * 60,
            env=ctx.env(),
            schema=SCHEMA,
            disallowed_tools=NO_TOOLS,
        )
        result = await runner.run(prompts.changelog(release, project, tasks))
    if result.rate_limited:
        await ctx.pause(result.rate_limited_until)
        return
    text = str(result.data.get("changelog") or "").strip() if result.ok else ""
    if not text:
        logger.warning("changelog of %s: not written: %s", release.version, result.summary)
    async with ctx.session_factory() as session:
        release = await session.get(Release, release_id)
        release.changelog = text
        await session.commit()
    logger.info("changelog of %s written, $%.2f", release.version, result.cost_usd)
    if text and release.tag:
        async with ctx.github() as gh:
            await publish(gh, release)


async def publish(gh: GitHubClient, release: Release) -> None:
    """The GitHub release of the version's tag, with the changelog. Never raises: it's a convenience."""
    if not (release.tag and release.changelog and release.release_prs):
        return
    try:
        await gh.create_release(
            release.tag, f"Версия {release.version}", release.changelog, release.release_prs[0]["repo"]
        )
    except httpx.HTTPError as exc:
        logger.warning("release %s: GitHub release not created: %s", release.version, exc)
