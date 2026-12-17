"""Developer: one Claude session per task round, then push and PR."""

from __future__ import annotations

import asyncio
import dataclasses
import logging
import uuid

import httpx
from sqlalchemy import select

from autodev import claude_models, notify, pm, review
from autodev.core.claude import ClaudeResult, ClaudeRunner
from autodev.core.models import Task, TaskStatus
from autodev.worker import brief, delivery, prompts, reviewer
from autodev.worker.context import WorkerContext
from autodev.worker.workspace import Workspace, branch_name

logger = logging.getLogger(__name__)


#: Waits between tries to open the PR while GitHub is down: the work is done and pushed, don't lose it.
PR_RETRY_SECONDS = (5, 30, 60, 120, 300)
#: A session that hit the time limit gets this long to wrap up.
WRAP_UP_SECONDS = 10 * 60
#: Out of time with work committed, a task gets this many more rounds on its pushed branch.
MAX_CONTINUATIONS = 2
#: Task metadata: rounds already continued after running out of time; the branch is pushed, no PR yet.
CONTINUED = "continued"


class TaskFailed(Exception):
    """The round failed for a reason worth showing to the owner."""


async def develop(ctx: WorkerContext, task_id: uuid.UUID, slot: str) -> None:
    """Run one development round for a task that is already ``in_progress``."""
    store = ctx.store
    task = await store.get(task_id)
    if task is None:
        return

    async def log(level: str, message: str, details: str | None = None) -> None:
        await store.log(task_id, message, level=level, details=details, agent=slot)

    async def cancelled() -> bool:
        current = await store.get(task_id)
        return current is None or current.status == TaskStatus.CANCELLED

    project = task.project
    ws: Workspace | None = None
    try:
        if project is None:
            raise TaskFailed("Task has no project")
        repo = project.repo()
        if repo is None:
            raise TaskFailed(f"Project {project.id} has no repo")

        fix: dict | None = (task.metadata_ or {}).get("fix")
        branch = task.branch or branch_name(task.ticket_number, task.title)
        # A round that ran out of time pushed its branch without a PR: the next one goes on from it.
        existing = bool(task.branch and (task.pr_number or (task.metadata_ or {}).get(CONTINUED)))
        task = await store.update(task_id, branch=branch, repo=repo["name"]) or task
        base = project.base_branch

        ws = Workspace(ctx.settings.workdir, str(task_id), repo["name"], ctx.env())
        await log("info", f"📥 {repo['name']}: {'branch ' + branch if existing else 'new branch from ' + base}")
        await ws.prepare(base, branch, existing)

        need_agent = True
        main: Task | None = None
        if fix and fix.get("kind") == "conflict" and existing:
            if await ws.merge_base(base):
                await log("info", f"🔀 Merged {base} without conflicts")
                need_agent = False

        if not existing and repo.get("setup"):
            await log("info", "⚙️ Running repo setup")
            try:
                out = await ws.run_setup(repo["setup"])
                await log("info", "⚙️ Setup done", details=out[-4000:] or None)
            except Exception as exc:  # setup helps the agent but is not required
                await log("warning", "⚙️ Setup failed, continuing without it", details=str(exc)[-4000:])

        if need_agent:
            deps = await _load_deps(ctx, task)
            # A follow-up/part is checked as part of its main task: the agent updates the main task's plan.
            main = await store.get(task.parent_id) if task.parent_id else None
            main_plan = list((main.metadata_ or {}).get("test_plan") or []) if main else []
            if brief.needed(task, fix, existing):
                written = await brief.write(ctx, task, project, main, ws.path, log, cancelled)
                if written.cancelled:
                    await log("warning", "⏹ Cancelled")
                    return
                if written.rate_limited:
                    await _requeue_rate_limited(ctx, task, written.rate_limited_until, slot)
                    return
                text = str(written.data.get("brief") or "").strip()
                if written.ok and text:
                    metadata = {**(task.metadata_ or {}), pm.BRIEF: text}
                    rating = written.data.get("complexity")
                    if rating in claude_models.COMPLEXITIES:  # picks the developer's model
                        metadata[claude_models.COMPLEXITY] = rating
                    rated = f", задача {claude_models.LABELS[rating]}" if rating in claude_models.LABELS else ""
                    await log("info", f"📝 ТЗ готово{rated}, ${written.cost_usd:.2f}", details=text)
                    task = await store.update(task_id, metadata_=metadata) or task
                else:  # the brief helps the developer but is not required
                    await log(
                        "warning",
                        "📝 PM не написал ТЗ — разработчик работает по задаче как есть",
                        details=written.summary or None,
                    )
            result = await _run_agent(ctx, task, project, repo, deps, fix, existing, ws.path, log, cancelled, main)
            if result.cancelled:
                await log("warning", "⏹ Cancelled")
                return
            if result.rate_limited:
                await _requeue_rate_limited(ctx, task, result.rate_limited_until, slot, result.session_id)
                return
            await log(
                "info",
                f"🧠 Agent finished: {result.num_turns} turns, ${result.cost_usd:.2f}",
                details=result.summary or None,
            )
            if result.timed_out and not result.ok and await _continue_later(ctx, task, ws, branch, result, slot, log):
                return
            if result.blocked:
                moved = await store.transition(
                    task_id,
                    TaskStatus.FAILED,
                    reason="agent is blocked",
                    by=slot,
                    only_from={TaskStatus.IN_PROGRESS},
                    error=result.summary,
                    session_id=result.session_id,
                )
                if moved:
                    await notify.blocked(moved, result.summary)
                return
            if not result.ok:
                raise TaskFailed(result.summary or "Agent session failed")
            result = await _review(ctx, task, project, fix, ws.path, log, cancelled, result, main)
            if result.cancelled:
                await log("warning", "⏹ Cancelled")
                return
            fields: dict = {"session_id": result.session_id or task.session_id}
            if not fix:
                fields["summary"] = result.summary
            title = agent_title(result.data.get("title"))
            if title and not existing and not (task.metadata_ or {}).get(OWNER_TITLE):
                fields["title"] = title  # before the PR is opened: it takes the title too
            metadata = dict(task.metadata_ or {})
            paths = _strings(result.data.get("check_paths"))
            if paths:
                metadata["check_paths"] = paths[:5]
            plan = _strings(result.data.get("test_plan"))
            if plan and main is not None:
                metadata["root_plan"] = {"base": main_plan, "plan": plan[: review.MAX_PLAN]}
            elif plan and plan[:15] != metadata.get("test_plan"):
                metadata = review.new_version(metadata, plan[:15])
            if metadata != (task.metadata_ or {}):
                fields["metadata_"] = metadata
            task = await store.update(task_id, **fields) or task

        if await ws.in_merge():
            unresolved = (await ws.git("diff", "--name-only", "--diff-filter=U")).strip()
            if unresolved:
                raise TaskFailed(f"Merge conflicts left unresolved:\n{unresolved}")
        await ws.commit_leftovers(f"chore: finish #{task.ticket_number} {task.title[:60]}")
        if await ws.commits_ahead(base) == 0:
            if main is not None and _new_plan(task):
                # Nothing to merge: delivery passes it on to the main task as if it had landed.
                await log("info", "🧪 Код менять не пришлось — обновлён только план проверки")
                await store.transition(
                    task_id,
                    TaskStatus.DEPLOYING,
                    reason="only the test plan changed",
                    by=slot,
                    only_from={TaskStatus.IN_PROGRESS},
                    error=None,
                )
                return
            raise TaskFailed("The agent finished without committing any change.\n\n" + (task.summary or ""))

        await ws.push(branch)
        pushed = (await ws.git("rev-parse", "HEAD")).strip()
        await log("info", f"⬆️ Pushed {branch}")
        pr_number, pr_url = await _ensure_pr(ctx, task, repo["name"], base, branch)

        metadata = dict(task.metadata_ or {})
        metadata.pop("fix", None)
        metadata.pop(CONTINUED, None)
        metadata[delivery.PUSHED_SHA] = pushed  # delivery judges only this commit's checks
        moved = await store.transition(
            task_id,
            TaskStatus.CI,
            reason=f"PR #{pr_number}",
            by=slot,
            only_from={TaskStatus.IN_PROGRESS},
            pr_number=pr_number,
            pr_url=pr_url,
            metadata_=metadata,
            error=None,
        )
        if moved is None:
            await log("warning", "Task changed state while running (cancelled?) — leaving the PR as is")

    except Exception as exc:
        reason = str(exc) if isinstance(exc, TaskFailed) else f"{type(exc).__name__}: {exc}"
        if not isinstance(exc, TaskFailed):
            logger.exception("task %s crashed", task_id)
        await log("error", f"❌ {reason.splitlines()[0][:200]}", details=reason)
        moved = await store.transition(
            task_id, TaskStatus.FAILED, reason="round failed", by=slot, only_from={TaskStatus.IN_PROGRESS}, error=reason
        )
        if moved:
            await notify.failed(moved, reason)
    finally:
        if ws is not None:
            ws.cleanup()


#: Task metadata: the owner renamed the task; the agent's title doesn't replace theirs.
OWNER_TITLE = "title_by_owner"


def agent_title(value) -> str | None:
    """The agent's title for the task, tidied; None if it gave none."""
    if not isinstance(value, str):
        return None
    title = " ".join(value.split()).strip("«»\"' .")
    return title[:140] or None


def _new_plan(task: Task) -> bool:
    """The follow-up proposes a plan for its main task other than the one it started from."""
    proposal = (task.metadata_ or {}).get("root_plan") or {}
    return bool(proposal.get("plan")) and proposal["plan"] != proposal.get("base")


def _strings(value) -> list[str]:
    return [v.strip() for v in value or [] if isinstance(v, str) and v.strip()]


async def _requeue_rate_limited(
    ctx: WorkerContext, task: Task, until, slot: str, session_id: str | None = None
) -> None:
    await ctx.pause(until)
    await ctx.store.transition(
        task.id,
        TaskStatus.QUEUED,
        reason=f"Claude limit, resumes {until:%H:%M} UTC",
        by=slot,
        only_from={TaskStatus.IN_PROGRESS},
        session_id=session_id or task.session_id,
    )


async def _developer(ctx: WorkerContext, task: Task, project, cwd: str) -> ClaudeRunner:
    return ClaudeRunner(
        cwd,
        **await ctx.claude("developer", task, project),
        timeout=ctx.settings.claude_timeout,
        env=ctx.env(),
        system_prompt_append=prompts.SYSTEM,
    )


async def _run_agent(ctx, task, project, repo, deps, fix, existing, cwd, log, cancelled, main=None) -> ClaudeResult:
    runner = await _developer(ctx, task, project, cwd)
    if fix and existing and task.session_id:
        await log("info", f"🧠 Resuming session for {fix.get('kind')} fix")
        result = await _run_in_time(
            runner,
            prompts.fix(fix.get("kind", ""), fix.get("details", ""), task, project, main),
            log,
            cancelled,
            main,
            resume=task.session_id,
        )
        if not result.session_missing:
            return result
        await log("warning", "Previous session is gone — starting a fresh one")

    if fix and existing:
        prompt = prompts.fix_fresh(fix.get("kind", ""), fix.get("details", ""), task, project, repo, deps, main)
    else:
        prompt = prompts.initial(task, project, repo, deps, main)
        if fix and fix.get("details"):
            prompt += "\n\n## Notes from the previous attempt\n" + fix["details"]
    await log("info", f"🧠 Agent started: {runner.model or 'CLI default'} · {runner.effort or 'default effort'}")
    return await _run_in_time(runner, prompt, log, cancelled, main)


async def _run_in_time(runner: ClaudeRunner, prompt: str, log, cancelled, main, resume=None) -> ClaudeResult:
    """Run the session; out of time, it gets one short turn to commit what it has instead of losing it all."""
    result = await runner.run(prompt, resume=resume, on_log=log, should_cancel=cancelled)
    if not (result.timed_out and result.session_id):
        return result
    await log("warning", "⏳ Время вышло — агент завершает начатое")
    runner.timeout = WRAP_UP_SECONDS
    wrapped = await runner.run(prompts.out_of_time(main), resume=result.session_id, on_log=log, should_cancel=cancelled)
    return dataclasses.replace(wrapped, timed_out=True)


async def _continue_later(ctx, task: Task, ws: Workspace, branch: str, result: ClaudeResult, slot: str, log) -> bool:
    """Out of time with work unfinished: push what is committed and queue another round on it.

    The time limit bounds one session, not the task: a big change that needed longer must not lose
    the work done so far. False when there is nothing to keep or the task has used its rounds.
    """
    metadata = dict(task.metadata_ or {})
    done = int(metadata.get(CONTINUED) or 0)
    await ws.commit_leftovers(f"wip: #{task.ticket_number} {task.title[:60]}")
    if done >= MAX_CONTINUATIONS or await ws.commits_ahead(task.project.base_branch) == 0:
        return False
    await ws.push(branch)
    metadata[CONTINUED] = done + 1
    metadata["fix"] = {"kind": "continue", "details": result.summary or ""}
    await log("info", f"⏳ Не успел за сессию — работа сохранена в {branch}, продолжу следующим раундом")
    await ctx.store.transition(
        task.id,
        TaskStatus.QUEUED,
        reason=f"out of time, continues ({done + 1}/{MAX_CONTINUATIONS})",
        by=slot,
        only_from={TaskStatus.IN_PROGRESS},
        session_id=result.session_id or task.session_id,
        metadata_=metadata,
    )
    return True


async def _review(ctx, task, project, fix, cwd, log, cancelled, result: ClaudeResult, main) -> ClaudeResult:
    """The reviewer's looks at the finished change, each followed by the developer's fixes.

    Returns the developer's latest result. The review only improves a working change: when it or
    a fix session fails, the change goes on as it is.
    """
    if not reviewer.needed(fix):
        return result
    earlier: list[dict] = []
    for _ in range(ctx.settings.review_rounds):
        looked = await reviewer.review(ctx, task, project, fix, cwd, result.summary, earlier, log, cancelled)
        if looked.cancelled:
            return looked
        if not looked.ok:
            await log("warning", "🔍 Ревью не получилось — изменение идёт дальше без него", details=looked.summary)
            return result
        found = reviewer.findings(looked)
        await log(
            "info",
            f"🔍 Ревью: замечаний {len(found)}, ${looked.cost_usd:.2f}",
            details="\n\n".join(filter(None, [looked.summary, reviewer.describe(found)])) or None,
        )
        if not found:
            return result
        developer = await _developer(ctx, task, project, cwd)
        fixed = await developer.run(
            prompts.review_fix(reviewer.describe(found), main),
            resume=result.session_id,
            on_log=log,
            should_cancel=cancelled,
        )
        if fixed.cancelled:
            return fixed
        if not fixed.ok:
            await log("warning", "🛠 Исправить по ревью не получилось", details=fixed.summary or None)
            return result
        await log("info", f"🛠 Исправлено по ревью: {fixed.num_turns} turns, ${fixed.cost_usd:.2f}")
        result, earlier = fixed, found
    return result


async def _load_deps(ctx: WorkerContext, task: Task) -> list[Task]:
    if not task.depends_on:
        return []
    async with ctx.session_factory() as session:
        rows = await session.execute(select(Task).where(Task.id.in_(task.depends_on)))
        return list(rows.scalars())


async def _ensure_pr(ctx: WorkerContext, task: Task, repo: str, base: str, branch: str) -> tuple[int, str]:
    if task.pr_number and task.pr_url:
        return task.pr_number, task.pr_url
    body = (task.summary or task.description or task.title).strip()
    metadata = task.metadata_ or {}
    plan = metadata.get("test_plan") or (metadata.get("root_plan") or {}).get("plan") or []
    if plan:
        body += "\n\n### Как проверить на stage\n" + "\n".join(f"{i}. {step}" for i, step in enumerate(plan, 1))
    body += f"\n\n---\nAutoDev task #{task.ticket_number}"
    if ctx.settings.public_url:
        body += f" · {ctx.settings.public_url.rstrip('/')}/tasks/{task.id}"
    async with ctx.github() as gh:
        for wait in (*PR_RETRY_SECONDS, None):
            try:
                pr = await _open_pr(gh, title=task.title, head=branch, base=base, body=body, repo=repo)
                break
            except httpx.HTTPError as exc:
                if wait is None or not _github_down(exc):
                    raise
                await ctx.store.log(
                    task.id, f"🔗 GitHub не открыл PR, повторю через {wait} с", level="warning", details=str(exc)
                )
                await asyncio.sleep(wait)
    await ctx.store.log(task.id, f"🔗 PR #{pr['number']}: {pr['html_url']}")
    return pr["number"], pr["html_url"]


async def _open_pr(gh, *, title: str, head: str, base: str, body: str, repo: str) -> dict:
    try:
        return await gh.create_pr(title=title, head=head, base=base, body=body, repo=repo)
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code != 422:
            raise
        pr = await gh.find_open_pr(head, base, repo)  # opened before, or by a try GitHub answered with an error
        if pr is None:
            raise TaskFailed(f"Could not open a PR: {exc.response.text[:500]}") from exc
        return pr


def _github_down(exc: httpx.HTTPError) -> bool:
    return not isinstance(exc, httpx.HTTPStatusError) or exc.response.status_code >= 500
