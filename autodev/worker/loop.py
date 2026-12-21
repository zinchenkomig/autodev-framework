"""Worker process: developer slots and the loops beside them — delivery, planner, PM, scout (and autopilot), chats, full diffs."""

from __future__ import annotations

import asyncio
import logging
import os
import signal
import uuid
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import case, func, select

from autodev.core import ownenv
from autodev.core.models import (
    MERGED_STATUSES,
    Agent,
    AgentStatus,
    Chat,
    ChatState,
    Project,
    Task,
    TaskStatus,
    TaskTransition,
)
from autodev.worker import acceptor, autopilot, changelog, chat, full_diff, planner, scout
from autodev.worker.context import WorkerContext
from autodev.worker.delivery import Delivery
from autodev.worker.developer import develop

logger = logging.getLogger(__name__)

PRIORITY_RANK = case(
    (Task.priority == "critical", 0),
    (Task.priority == "high", 1),
    (Task.priority == "normal", 2),
    else_=3,
)

#: How often an idle chat slot looks for a new message: the owner is waiting.
#: Exit status when the worker's own venv was replaced (see ``ownenv``); systemd restarts it.
EXIT_OWN_ENV = 70
CHAT_POLL_SECONDS = 2

#: Agent row whose ``enabled`` flag pauses all developer slots.
DEVELOPER_SWITCH = "developer"


def resolve_project(task: Task, projects: list[Project]) -> Project | None:
    """Project for a task that only knows its repo (e.g. created by the PM chat)."""
    if task.project_id:
        return next((p for p in projects if p.id == task.project_id), None)
    if task.repo:
        matches = [p for p in projects if p.repo(task.repo) is not None]
        return matches[0] if len(matches) == 1 else None
    return projects[0] if len(projects) == 1 else None


class Worker:
    def __init__(self, ctx: WorkerContext) -> None:
        self.ctx = ctx
        self._claim_lock = asyncio.Lock()
        self.stopping = asyncio.Event()
        self._drain_logged = False
        #: Tasks this process's slots are running; any other in_progress task is an orphan.
        self._held: set[uuid.UUID] = set()
        #: Agent rows this process has marked working, and chats it is answering. A row the DB shows
        #: busy but this process isn't running blocks autodev-update (it waits for running sessions).
        self._working: set[str] = set()
        self._chat_lock = asyncio.Lock()
        self._answering: set[uuid.UUID] = set()
        self._own_env = ownenv.Guard()

    async def run(self) -> None:
        slots = [f"developer-{i + 1}" for i in range(max(1, self.ctx.settings.worker_slots))]
        await self.register_agents(slots)
        await self.recover()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, self.stop)
        logger.info("worker started: %d developer slot(s)", len(slots))
        await asyncio.gather(
            *(self.slot_loop(name) for name in slots),
            *(self.chat_loop() for _ in range(max(1, self.ctx.settings.chat_slots))),
            self.delivery_loop(),
            self.planner_loop(),
            self.changelog_loop(),
            self.acceptance_loop(),
            self.scout_loop(),
            self.full_diff_loop(),
        )
        logger.info("worker stopped")

    def stop(self) -> None:
        """Graceful stop: take no new tasks, let running Claude sessions finish, then return from run()."""
        if not self.stopping.is_set():
            logger.info("stop requested — finishing running tasks, taking no new ones")
            self.stopping.set()

    def check_own_env(self) -> None:
        """Exit when the worker's venv was replaced under it: nothing works until a restart on a repaired one.

        Modules not imported yet and data files (CA certificates) are gone, so every tick and every
        task would fail from here on. systemd restarts the worker; the unit syncs the venv first, and
        the tasks that were running are requeued at start.
        """
        if self._own_env.replaced():
            logger.critical(
                "the worker's Python environment %s was replaced — exiting to restart on a repaired one",
                self._own_env.marker.parent,
            )
            logging.shutdown()
            os._exit(EXIT_OWN_ENV)

    def draining(self) -> bool:
        """An update is waiting: don't start new tasks (running ones continue)."""
        drain = Path(self.ctx.settings.drain_file).exists()
        if drain != self._drain_logged:
            logger.info("update pending — not taking new tasks" if drain else "update done — taking tasks again")
            self._drain_logged = drain
        return drain

    async def _sleep(self, seconds: float) -> None:
        """Sleep that ends early on stop()."""
        try:
            await asyncio.wait_for(self.stopping.wait(), timeout=seconds)
        except TimeoutError:
            pass

    async def register_agents(self, slots: list[str]) -> None:
        async with self.ctx.session_factory() as session:
            for agent_id, role in [
                (DEVELOPER_SWITCH, "developer"),
                *((s, "developer") for s in slots),
                ("delivery", "delivery"),
                (planner.AGENT, "planner"),
                (changelog.AGENT, "changelog"),
                (acceptor.AGENT, "pm"),
                (scout.AGENT, "scout"),
            ]:
                agent = await session.get(Agent, agent_id)
                if agent is None:
                    session.add(Agent(id=agent_id, role=role, status=AgentStatus.IDLE))
                else:
                    agent.status = AgentStatus.IDLE
                    agent.current_task_id = None
            await session.commit()

    async def recover(self) -> None:
        """Tasks (and chats) left in progress by a previous process go back to the queue."""
        await chat.recover(self.ctx)
        await scout.recover(self.ctx)
        await self.requeue_orphans("worker restarted")

    async def requeue_orphans(self, reason: str) -> list[uuid.UUID]:
        """In-progress tasks no slot of this process is running go back to the queue; agent rows
        marked working that this process isn't running go idle.

        A round whose own failure handling couldn't reach the database (Postgres restarting) leaves
        its task in_progress and its agent working; the task counts against the project's
        ``max_parallel`` and both make autodev-update wait forever. Runs at start and on every
        delivery tick.
        """
        async with self._claim_lock, self.ctx.session_factory() as session:
            query = select(Task).where(Task.status == TaskStatus.IN_PROGRESS)
            if self._held:
                query = query.where(Task.id.not_in(self._held))
            rows = await session.execute(query)
            orphans = list(rows.scalars())
            for task in orphans:
                task.status = TaskStatus.QUEUED
                task.assigned_to = None
                task.status_changed_at = datetime.now(UTC)
                session.add(
                    TaskTransition(
                        task_id=task.id,
                        from_status=TaskStatus.IN_PROGRESS,
                        to_status=TaskStatus.QUEUED,
                        reason=reason,
                        triggered_by="worker",
                    )
                )
            busy = select(Agent).where(Agent.status == AgentStatus.WORKING)
            if self._working:
                busy = busy.where(Agent.id.not_in(self._working))
            for agent in (await session.execute(busy)).scalars():
                logger.warning("agent %s was marked working with nothing running — idle", agent.id)
                agent.status = AgentStatus.IDLE
                agent.current_task_id = None
            await session.commit()
        for task in orphans:
            logger.warning("task #%s was in_progress with no slot running it — back to the queue", task.ticket_number)
        return [t.id for t in orphans]

    async def release_orphan_chats(self) -> list[uuid.UUID]:
        """Chats shown as being answered that no chat slot is answering stop (the owner can write again).

        Not requeued: a chat whose answer keeps crashing would otherwise run paid sessions forever.
        """
        async with self._chat_lock, self.ctx.session_factory() as session:
            query = select(Chat).where(Chat.state == ChatState.ANSWERING)
            if self._answering:
                query = query.where(Chat.id.not_in(self._answering))
            orphans = list((await session.execute(query)).scalars())
            for item in orphans:
                item.state = ChatState.IDLE
                item.activity = None
            await session.commit()
        for item in orphans:
            logger.warning("chat %s was answering with no slot running it — stopped", item.id)
        return [c.id for c in orphans]

    async def slot_loop(self, name: str) -> None:
        while not self.stopping.is_set():
            try:
                if self.ctx.paused():
                    remaining = (self.ctx.paused_until - datetime.now(UTC)).total_seconds()
                    await self._sleep(min(max(remaining, 1), 60))
                    continue
                runnable = not self.draining() and await self.developers_enabled()
                task_id = await self.claim(name) if runnable else None
                if task_id is None:
                    await self._sleep(self.ctx.settings.poll_interval)
                    continue
                try:
                    await self._agent_status(name, AgentStatus.WORKING, task_id)
                    await develop(self.ctx, task_id, name)
                finally:
                    self._held.discard(task_id)
                    await self._agent_status(name, AgentStatus.IDLE, None)
            except Exception:
                logger.exception("slot %s crashed — continuing", name)
                await self._sleep(5)

    async def full_diff_loop(self) -> None:
        """Rebuild the one-diff view of a task and its follow-ups after their merges."""
        try:
            await full_diff.backfill(self.ctx)
        except Exception:
            logger.exception("full diff backfill failed")
        while not self.stopping.is_set():
            try:
                for root_id in await full_diff.pending(self.ctx):
                    await full_diff.rebuild(self.ctx, root_id)
                await self._sleep(self.ctx.settings.poll_interval)
            except Exception:
                logger.exception("full diff rebuild failed — retrying later")
                await self._sleep(300)

    async def planner_loop(self) -> None:
        """Test-plan refreshes the owner asked for."""
        await self._one_at_a_time(planner.AGENT, planner.next_request, planner.refresh_plan)

    async def changelog_loop(self) -> None:
        """The big changes of each release, for the owner to tell versions apart."""
        await self._one_at_a_time(changelog.AGENT, changelog.next_request, changelog.write, tasks=False)

    async def acceptance_loop(self) -> None:
        """The PM accepts main tasks on stage before the owner is called."""
        await self._one_at_a_time(acceptor.AGENT, acceptor.next_request, acceptor.accept)

    async def scout_loop(self) -> None:
        """The scout walks idle projects and finds what to change; the autopilot ships what it brought."""

        async def next_run(ctx: WorkerContext) -> str | None:
            # A ready batch goes to prod before the scout looks for the next one.
            await autopilot.tick(ctx)
            return await scout.next_run(ctx)

        await self._one_at_a_time(scout.AGENT, next_run, scout.run)

    async def _one_at_a_time(self, agent: str, next_item, run, *, tasks: bool = True) -> None:
        """An agent beside the developer slots: takes what *next_item* returns (a task or project id,
        or, with *tasks* off, any other id) and runs it, one at a time. Paused with the developers."""
        while not self.stopping.is_set():
            try:
                runnable = not self.ctx.paused() and not self.draining() and await self.developers_enabled()
                item = await next_item(self.ctx) if runnable else None
                if item is None:
                    await self._sleep(self.ctx.settings.poll_interval)
                    continue
                current = item if tasks and isinstance(item, uuid.UUID) else None  # the agent row points at tasks
                await self._agent_status(agent, AgentStatus.WORKING, current)
                try:
                    await run(self.ctx, item)
                finally:
                    await self._agent_status(agent, AgentStatus.IDLE, None)
            except Exception:
                logger.exception("%s crashed — continuing", agent)
                await self._sleep(5)

    async def chat_loop(self) -> None:
        """Answer the owner in chats. Not paused with the developers: a question needs no code changes."""
        while not self.stopping.is_set():
            try:
                runnable = not self.ctx.paused() and not self.draining()
                async with self._chat_lock:
                    chat_id = await chat.claim(self.ctx) if runnable else None
                    if chat_id is not None:
                        self._answering.add(chat_id)
                if chat_id is None:
                    await self._sleep(CHAT_POLL_SECONDS)
                    continue
                try:
                    await chat.answer(self.ctx, chat_id)
                finally:
                    self._answering.discard(chat_id)
            except Exception:
                logger.exception("chat slot crashed — continuing")
                await self._sleep(5)

    async def delivery_loop(self) -> None:
        delivery = Delivery(self.ctx)
        while not self.stopping.is_set():
            self.check_own_env()
            try:
                await delivery.tick()
            except Exception:
                logger.exception("delivery tick failed")
            try:
                chat.sweep(self.ctx.settings.workdir)
            except Exception:
                logger.exception("sweeping chat checkouts failed")
            try:
                await self.requeue_orphans("no slot was running it (lost after a worker error)")
            except Exception:
                logger.exception("requeueing orphaned tasks failed")
            try:
                await self.release_orphan_chats()
            except Exception:
                logger.exception("releasing orphaned chats failed")
            try:
                await self._heartbeat()
            except Exception:
                logger.exception("heartbeat failed")
            await self._sleep(self.ctx.settings.poll_interval * 2)

    async def _heartbeat(self) -> None:
        """Lets the dashboard tell a live worker from a dead one."""
        async with self.ctx.session_factory() as session:
            agent = await session.get(Agent, "delivery")
            if agent is not None:
                agent.last_run_at = datetime.now(UTC)
                await session.commit()

    async def developers_enabled(self) -> bool:
        async with self.ctx.session_factory() as session:
            switch = await session.get(Agent, DEVELOPER_SWITCH)
            return switch is None or switch.enabled

    async def claim(self, slot: str) -> uuid.UUID | None:
        """Atomically pick the next runnable queued task and mark it in_progress."""
        async with self._claim_lock, self.ctx.session_factory() as session:
            projects = list((await session.execute(select(Project))).scalars())
            running = dict(
                (
                    await session.execute(
                        select(Task.project_id, func.count())
                        .where(Task.status == TaskStatus.IN_PROGRESS)
                        .group_by(Task.project_id)
                    )
                ).all()
            )
            candidates = (
                await session.execute(
                    select(Task)
                    .where(Task.status == TaskStatus.QUEUED)
                    .order_by(PRIORITY_RANK, Task.created_at)
                    .limit(50)
                    .with_for_update(skip_locked=True, of=Task)
                )
            ).scalars()

            for task in candidates:
                project = resolve_project(task, projects)
                if project is None:
                    task.status = TaskStatus.FAILED
                    task.error = "Can't tell which project this task belongs to — set the project and retry."
                    task.status_changed_at = datetime.now(UTC)
                    session.add(
                        TaskTransition(
                            task_id=task.id,
                            from_status=TaskStatus.QUEUED,
                            to_status=TaskStatus.FAILED,
                            reason="no project",
                            triggered_by=slot,
                        )
                    )
                    continue
                if not project.enabled or running.get(project.id, 0) >= project.max_parallel:
                    continue
                if not await self._deps_merged(session, task):
                    continue

                task.project_id = project.id
                task.status = TaskStatus.IN_PROGRESS
                task.assigned_to = slot
                task.status_changed_at = datetime.now(UTC)
                fix = (task.metadata_ or {}).get("fix")
                session.add(
                    TaskTransition(
                        task_id=task.id,
                        from_status=TaskStatus.QUEUED,
                        to_status=TaskStatus.IN_PROGRESS,
                        reason=f"{fix['kind']} fix" if fix else None,
                        triggered_by=slot,
                    )
                )
                await session.commit()
                self._held.add(task.id)  # under the claim lock: requeue_orphans can't see it unheld
                return task.id

            await session.commit()  # persist "no project" failures, release locks
            return None

    @staticmethod
    async def _deps_merged(session, task: Task) -> bool:
        if not task.depends_on:
            return True
        statuses = (await session.execute(select(Task.status).where(Task.id.in_(task.depends_on)))).scalars().all()
        return all(s in MERGED_STATUSES for s in statuses)

    async def _agent_status(self, agent_id: str, status: AgentStatus, task_id: uuid.UUID | None) -> None:
        if status == AgentStatus.WORKING:
            self._working.add(agent_id)
        else:
            self._working.discard(agent_id)
        async with self.ctx.session_factory() as session:
            agent = await session.get(Agent, agent_id)
            if agent is not None:
                agent.status = status
                agent.current_task_id = task_id
                if status == AgentStatus.WORKING:
                    agent.last_run_at = datetime.now(UTC)
                    agent.total_runs += 1
                await session.commit()
