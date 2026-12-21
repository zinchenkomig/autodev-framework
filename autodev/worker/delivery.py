"""Delivery: PR checks → merge into stage → wait for stage → on_stage.

Polls GitHub (no inbound webhooks needed). Each step is idempotent, so a
restart simply resumes from the current task status.
"""

from __future__ import annotations

import logging
import re
import uuid
from datetime import UTC, datetime

import httpx
from sqlalchemy import String, cast, select

from autodev import autopilot, notify, pm, review, scaffold, scout, versions
from autodev.core.models import OPEN_STATUSES, Project, Release, ReleaseStatus, Task, TaskArtifact, TaskStatus
from autodev.integrations.github import GitHubClient
from autodev.worker import acceptor, changelog, cluster, full_diff, qa
from autodev.worker.context import WorkerContext

logger = logging.getLogger(__name__)

FAILED_CONCLUSIONS = {"failure", "timed_out", "action_required", "startup_failure"}
OK_CONCLUSIONS = {"success", "neutral", "skipped"}
#: A check that was stopped before it could say anything: its job ran into the time limit, the runner was
#: lost. On a commit's latest run that is not a pass: a suite that outgrew its limit once ended like this
#: on every pull request for three days, and everything merged unchecked.
NO_VERDICT = {"cancelled"}
#: ``Task.created_by`` of the task that fixes stage's red checks after a release failed on them.
RELEASE_FIX = "release"
#: How long a release waits for its changelog (autodev/worker/changelog.py) before it goes out without.
CHANGELOG_WAIT = 10 * 60
#: After a release merges, how long its prod commit may show no checks before nothing is taken to run there.
PROD_CHECKS_WAIT = 3 * 60
#: Task metadata: the commit the developer last pushed. Right after a push GitHub may still report the
#: PR's previous head for a while — and that head's red checks are the ones the round just fixed.
PUSHED_SHA = "pushed_sha"
#: Task metadata: the PR head whose red checks the last CI fix round was sent to fix.
FIX_HEAD = "fix_head"
_MIGRATION = re.compile(r"(^|/)(migrations?|alembic/versions)/")
_SHA = re.compile(r"\b[0-9a-f]{7,40}\b")


def _age(since: datetime) -> float:
    if since.tzinfo is None:
        since = since.replace(tzinfo=UTC)
    return (datetime.now(UTC) - since).total_seconds()


def summarize_checks(runs: list[dict]) -> tuple[str, list[dict]]:
    """Return ("pending" | "failed" | "passed" | "none", failed_runs)."""
    if not runs:
        return "none", []
    # Only the latest run per check name matters (re-runs supersede).
    latest: dict[str, dict] = {}
    for run in runs:
        name = run.get("name", "")
        if name not in latest or (run.get("started_at") or "") > (latest[name].get("started_at") or ""):
            latest[name] = run
    failed = [
        r
        for r in latest.values()
        if r.get("status") == "completed" and r.get("conclusion") in FAILED_CONCLUSIONS | NO_VERDICT
    ]
    if failed:
        return "failed", failed
    if any(r.get("status") != "completed" for r in latest.values()):
        return "pending", []
    return "passed", []


async def migrations_clash(gh: GitHubClient, repo: str, base: str, head: str) -> bool:
    """Both *head* and, since they split, *base* bring migrations: each is fine alone, but together they may
    share a number or a parent, and then no later deploy of stage works. Only checks on both can tell."""
    for ours, theirs in ((base, head), (head, base)):
        files = (await gh.compare(ours, theirs, repo=repo)).get("files") or []
        if not any(_MIGRATION.search(f["filename"]) for f in files):
            return False
    return True


def _conclusion(check: dict) -> str:
    """The check's conclusion as the agent that fixes it should read it."""
    if check.get("conclusion") in NO_VERDICT:
        return f"{check['conclusion']} (stopped before it finished, e.g. by the job's time limit; it has to finish and pass)"
    return str(check.get("conclusion"))


def _describe_checks(failed: list[dict]) -> str:
    return "\n".join(
        f"- {r.get('name')}: {_conclusion(r)} — {r.get('html_url') or r.get('details_url') or ''}"
        + (f"\n  {(r.get('output') or {}).get('summary', '')[:500]}" if (r.get("output") or {}).get("summary") else "")
        for r in failed
    )


async def _fix_release(ctx: WorkerContext, project: Project, release: Release, red: str, prod: bool = False) -> Task:
    """Stage's checks (or the prod deploy) are red: a task to fix them on stage; the next release carries it."""
    async with ctx.session_factory() as session:
        open_fix = await session.scalar(
            select(Task).where(
                Task.project_id == project.id, Task.created_by == RELEASE_FIX, Task.status.in_(OPEN_STATUSES)
            )
        )
        if open_fix is not None:
            return open_fix
        entry = (release.release_prs or [{}])[0]
        if prod:
            title = f"Релиз {release.version}: не выкатился на прод"
            what = (
                f"Релиз {release.version} ({entry.get('pr_url', '')}) влит в {project.prod_branch}, но проверки "
                f"или деплой на его коммите красные, и повторный запуск их не исправил: прод может работать на "
                "старой версии или с несовместимой схемой базы."
            )
        else:
            title = f"Релиз {release.version}: красные проверки на stage"
            what = (
                f"Релиз {release.version} ({entry.get('pr_url', '')}) не ушёл в прод: проверки stage красные, "
                "и повторный запуск их не исправил."
            )
        fix = Task(
            title=title,
            description=f"{what}\n\n{red}\n\nПочини на {project.base_branch} так, чтобы они проходили "
            "надёжно. Если тест нестабильный, найди причину и сделай его устойчивым, а не ослабляй проверку.",
            project_id=project.id,
            repo=entry.get("repo"),
            priority="high",
            created_by=RELEASE_FIX,
            status=TaskStatus.QUEUED,
        )
        session.add(fix)
        await session.commit()
        await session.refresh(fix)
        return fix


def extract_sha(body: str) -> str | None:
    """Pull a commit SHA out of a version endpoint response (JSON or text)."""
    match = _SHA.search(body.lower())
    return match.group(0) if match else None


class Delivery:
    def __init__(self, ctx: WorkerContext) -> None:
        self.ctx = ctx
        self.store = ctx.store

    async def tick(self) -> None:
        async with self.ctx.session_factory() as session:
            rows = await session.execute(
                select(Task).where(Task.status.in_([TaskStatus.CI, TaskStatus.DEPLOYING])).order_by(Task.created_at)
            )
            tasks = list(rows.scalars())
            releases = list(
                (await session.execute(select(Release).where(Release.status == ReleaseStatus.PENDING))).scalars()
            )
        async with self.ctx.github() as gh:
            for task in tasks:
                try:
                    if task.status == TaskStatus.CI:
                        await self.check_pr(gh, task)
                    else:
                        await self.check_deploy(gh, task)
                except httpx.HTTPError as exc:
                    logger.warning("delivery: task #%s: GitHub error %s", task.ticket_number, exc)
                except Exception:
                    logger.exception("delivery: task #%s", task.ticket_number)
            for release in releases:
                try:
                    await advance_release(self.ctx, gh, release.id)
                except Exception:
                    logger.exception("delivery: release %s", release.version)
        await self.start_held_acceptance()

    # -- CI → merge ---------------------------------------------------------

    async def check_pr(self, gh: GitHubClient, task: Task) -> None:
        if not task.pr_number or not task.repo:
            await self.fail(task, "Task is in CI but has no PR")
            return
        pr = await gh.get_pr(task.pr_number, repo=task.repo)

        if pr.get("merged"):
            await self.merged(gh, task, pr.get("merge_commit_sha"), "merged outside AutoDev")
            return
        if pr.get("state") == "closed":
            await self.fail(task, f"PR {task.pr_url} was closed without merging")
            return
        pushed = (task.metadata_ or {}).get(PUSHED_SHA)
        if (
            pushed
            and pr["head"]["sha"] != pushed
            and _age(task.status_changed_at) < self.ctx.settings.checks_grace_seconds
        ):
            return  # GitHub hasn't caught up with our push: its head and checks are the previous round's
        if pr.get("mergeable_state") == "dirty":
            await self.schedule_fix(task, "conflict", "")
            return

        runs = await gh.get_check_runs(pr["head"]["sha"], repo=task.repo)
        state, failed = summarize_checks(runs)
        if state == "failed":
            if refusal := await self.ctx.outage.reason(gh, task.repo, runs):
                await self.wait_for_actions(task, refusal)
                return
            details = "\n".join(
                f"- {r.get('name')}: {_conclusion(r)} — {r.get('html_url') or r.get('details_url') or ''}"
                + (
                    f"\n  {(r.get('output') or {}).get('summary', '')[:500]}"
                    if (r.get("output") or {}).get("summary")
                    else ""
                )
                for r in failed
            )
            head = pr["head"]["sha"]
            stopped = all(r.get("conclusion") in NO_VERDICT for r in failed)
            if (stopped or (task.metadata_ or {}).get(FIX_HEAD) == head) and await self.ctx.outage.second_chance(
                gh, task.repo, failed
            ):
                # Checks that were only stopped may have lost their runner. Or the last round committed
                # nothing: the agent found no fault in the code (a runner that died, a flaky test), and
                # the same red run would only burn the next round in seconds.
                await self.store.log(
                    task.id,
                    "🔁 Проверки оборвались без результата — перезапускаю"
                    if stopped
                    else "🔁 Агент не нашёл ошибки в коде — перезапускаю упавшие проверки",
                )
                await self.store.update(task.id, status_changed_at=datetime.now(UTC))
                return
            await self.schedule_fix(task, "ci", "Failing checks:\n" + details, head=head)
            return
        if state == "pending":
            if _age(task.status_changed_at) > self.ctx.settings.ci_timeout:
                await self.fail(
                    task, f"Checks on {task.pr_url} still running after {self.ctx.settings.ci_timeout // 60} min"
                )
            return
        if state == "none" and _age(task.status_changed_at) < self.ctx.settings.checks_grace_seconds:
            return  # give CI a moment to register its checks
        if pr.get("mergeable") is None:
            return  # GitHub still computing mergeability
        if task.project and await migrations_clash(gh, task.repo, task.project.base_branch, pr["head"]["sha"]):
            await self.recheck_with_base(gh, task, pr["head"]["sha"])
            return

        try:
            result = await gh.merge_pr(
                task.pr_number,
                merge_method="squash",
                repo=task.repo,
                commit_title=f"{task.title} (#{task.pr_number})",
            )
        except httpx.HTTPStatusError as exc:
            # 405: not mergeable (branch protection, required review…); 409: head moved.
            note = f"Merge refused ({exc.response.status_code}): {exc.response.text[:300]}"
            metadata = dict(task.metadata_ or {})
            if metadata.get("merge_blocked") != note:
                metadata["merge_blocked"] = note
                await self.store.update(task.id, metadata_=metadata)
                await self.store.log(task.id, f"⛔ {note}", level="warning")
            return
        await self.merged(
            gh, task, result.get("sha"), f"merged into {task.project.base_branch if task.project else 'base'}"
        )

    async def recheck_with_base(self, gh: GitHubClient, task: Task, head: str) -> None:
        """Bring the base branch into the PR and wait for its checks again; red ones become a fix round."""
        await gh.update_branch(task.pr_number, head, repo=task.repo)
        await self.store.log(task.id, "🔄 На stage появились новые миграции — обновил ветку, проверки идут заново")
        metadata = dict(task.metadata_ or {})
        metadata.pop(PUSHED_SHA, None)  # GitHub makes the new head, not us
        await self.store.update(task.id, status_changed_at=datetime.now(UTC), metadata_=metadata)

    async def merged(self, gh: GitHubClient, task: Task, sha: str | None, reason: str) -> None:
        metadata = dict(task.metadata_ or {})
        metadata.pop("merge_blocked", None)
        metadata.pop("actions_refused", None)
        if task.project and await scaffold.build_image(gh, task.repo, task.project.base_branch, self.ctx.settings):
            await self.store.log(task.id, f"🐳 Image build started for {task.project.base_branch}")
        await self.store.transition(
            task.id,
            TaskStatus.DEPLOYING,
            reason=reason,
            by="delivery",
            only_from={TaskStatus.CI},
            merge_sha=sha,
            metadata_=metadata,
        )
        if sha:
            await self.store.patch_metadata(task.root_id, lambda m: m.update({full_diff.PENDING: True}))

    async def wait_for_actions(self, task: Task, reason: str) -> None:
        """GitHub refuses to run the jobs: the task stays where it is, and its timeout doesn't run meanwhile."""
        metadata = dict(task.metadata_ or {})
        if metadata.get("actions_refused") != reason:
            metadata["actions_refused"] = reason
            await self.store.log(
                task.id, "💳 GitHub не запустил проверки — жду и перезапускаю их сам", level="warning", details=reason
            )
        await self.store.update(task.id, metadata_=metadata, status_changed_at=datetime.now(UTC))

    async def schedule_fix(self, task: Task, kind: str, details: str, head: str | None = None) -> None:
        if task.attempts >= self.ctx.settings.max_fix_attempts:
            await self.fail(task, f"Gave up after {task.attempts} fix rounds ({kind}).\n{details}")
            return
        metadata = dict(task.metadata_ or {})
        metadata["fix"] = {"kind": kind, "details": details}
        if head:
            metadata[FIX_HEAD] = head
        await self.store.transition(
            task.id,
            TaskStatus.QUEUED,
            reason=f"{kind} fix #{task.attempts + 1}",
            by="delivery",
            only_from={TaskStatus.CI},
            attempts=task.attempts + 1,
            metadata_=metadata,
        )

    async def fail(self, task: Task, reason: str) -> None:
        moved = await self.store.transition(
            task.id,
            TaskStatus.FAILED,
            reason=reason.splitlines()[0][:120],
            by="delivery",
            only_from={TaskStatus.CI, TaskStatus.DEPLOYING},
            error=reason,
        )
        if moved:
            await notify.failed(moved, reason)

    # -- merged → on stage --------------------------------------------------

    async def check_deploy(self, gh: GitHubClient, task: Task) -> None:
        project = task.project
        repo = project.repo(task.repo) if project else None
        if project is None or repo is None or not task.merge_sha:
            await self.on_stage(task, "no deploy tracking configured")
            return

        limit = self.ctx.settings.deploy_timeout
        if repo.get("version_url"):
            deployed = await self._deployed_sha(repo["version_url"])
            if deployed and await gh.contains_commit(deployed, task.merge_sha, repo=task.repo):
                await self.on_stage(task, f"stage runs {deployed[:7]}")
                return
            if scaffold.deployed(task.repo, self.ctx.settings) and await self.check_cluster(gh, task, project):
                return
        else:
            verdict = await self._workflows_verdict(gh, task, project.base_branch)
            if verdict == "deployed":
                await self.on_stage(task, "stage workflows passed")
                return
            if verdict == "failed":
                checks = await gh.get_check_runs(task.merge_sha, repo=task.repo)
                if refusal := await self.ctx.outage.reason(gh, task.repo, checks):
                    await self.wait_for_actions(task, refusal)
                    return
                await self.fix_forward(task, await self._failed_workflows(gh, task, project.base_branch))
                return
            if verdict == "no-workflows":
                await self.on_stage(task, "repo has no deploy workflows")
                return
            if verdict == "running":
                # The deploy is alive but may wait in the queue for a busy shared runner:
                # that is not a stuck deploy, so it gets the CI limit instead of the deploy one.
                limit = max(limit, self.ctx.settings.ci_timeout)

        if _age(task.status_changed_at) > limit:
            await self.fail(task, f"Change did not reach stage within {limit // 60} min")

    async def check_cluster(self, gh: GitHubClient, task: Task, project: Project) -> bool:
        """Fix a broken stage deploy forward instead of waiting for the timeout. True if handled.

        A failed image build, migration or crash-looping app that includes this task's
        merge becomes a fix task with the logs. This task keeps waiting in DEPLOYING:
        the fix's commit contains its change, so it reaches stage together with the fix.
        """
        fix_id = (task.metadata_ or {}).get("deploy_fix")
        if fix_id:
            fix = await self.store.get(uuid.UUID(fix_id))
            return fix is not None and fix.status in OPEN_STATUSES  # waiting for the fix, no timeout
        failure = await self._image_build_failure(gh, task, project.base_branch) or await cluster.diagnose(task.repo)
        if failure is None or not await gh.contains_commit(failure.sha, task.merge_sha, repo=task.repo):
            return False
        if refusal := await self.ctx.outage.reason(gh, task.repo, await gh.get_check_runs(failure.sha, repo=task.repo)):
            await self.wait_for_actions(task, refusal)
            return True
        await self.fix_forward(task, failure)
        return True

    async def fix_forward(self, task: Task, failure: cluster.DeployFailure) -> None:
        """A stage deploy that broke with this task's merge becomes a fix task; this one waits for it.

        The stage stays broken for everyone until someone fixes it, so failing the task alone
        would leave it broken until the next release trips over it. Waiting ends when the fix
        lands (its commit carries this change) or the fix fails (then this task fails too).
        """
        fix_id = (task.metadata_ or {}).get("deploy_fix")
        if fix_id:
            fix = await self.store.get(uuid.UUID(fix_id))
            if fix is not None and fix.status in OPEN_STATUSES:
                return
            await self.fail(task, failure.text)
            return
        if task.created_by == "deploy":  # a deploy fix that broke stage again: stop, the owner looks
            await self.fail(task, failure.text)
            return
        fix = Task(
            title=f"Stage: деплой упал после #{task.ticket_number}",
            description=failure.text
            + f"\n\nИзменение, после которого упало: #{task.ticket_number} {task.title} ({task.pr_url or 'no PR'})."
            + "\nПочини так, чтобы stage снова поднялся. Если упала миграция, учти, что на stage-базе она "
            + "могла выполниться частично.",
            project_id=task.project_id,
            repo=task.repo,
            priority="high",
            depends_on=[task.id],
            parent_id=task.root_id,
            created_by="deploy",
            status=TaskStatus.QUEUED,
            metadata_=task.carried(),
        )
        async with self.ctx.session_factory() as session:
            session.add(fix)
            await session.commit()
            await session.refresh(fix)
        await self.store.update(task.id, metadata_={**(task.metadata_ or {}), "deploy_fix": str(fix.id)})
        await self.store.log(
            task.id, f"💥 Деплой на stage упал — исправление #{fix.ticket_number}", level="error", details=failure.text
        )
        await notify.failed(task, f"Деплой на stage упал, исправление #{fix.ticket_number}:\n{failure.text[:500]}")

    async def _failed_workflows(self, gh: GitHubClient, task: Task, base: str) -> cluster.DeployFailure:
        runs = await gh.list_workflow_runs(task.repo, branch=base, event="push", per_page=50)
        failed = [r for r in runs if r["head_sha"] == task.merge_sha and r.get("conclusion") in FAILED_CONCLUSIONS]
        lines = [
            f"- {r.get('name') or r.get('path') or 'workflow'}: {r.get('html_url')} "
            f"(`gh run view {r.get('id')} --log-failed`)"
            for r in failed
        ]
        return cluster.DeployFailure(
            sha=task.merge_sha or "",
            text=f"Stage deploy workflow failed for {(task.merge_sha or '')[:7]} in {task.repo}:\n" + "\n".join(lines),
        )

    async def _image_build_failure(self, gh: GitHubClient, task: Task, branch: str) -> cluster.DeployFailure | None:
        runs = await gh.list_workflow_runs(task.repo, branch=branch, per_page=10)
        builds = [r for r in runs if r.get("path", "").endswith(scaffold.IMAGE_WORKFLOW_PATH)]
        latest = max(builds, key=lambda r: r.get("created_at") or "", default=None)
        if latest is None or latest.get("conclusion") not in FAILED_CONCLUSIONS:
            return None
        return cluster.DeployFailure(
            sha=latest["head_sha"],
            text=f"Сборка образа упала: {latest.get('html_url')} (смотри `gh run view {latest.get('id')} --log-failed`).",
        )

    async def _deployed_sha(self, url: str) -> str | None:
        try:
            async with httpx.AsyncClient(timeout=10, follow_redirects=True) as client:
                resp = await client.get(url, headers={"Cache-Control": "no-cache"})
            return extract_sha(resp.text) if resp.status_code == 200 else None
        except httpx.HTTPError:
            return None

    async def _workflows_verdict(self, gh: GitHubClient, task: Task, base: str) -> str:
        """deployed / failed / running / pending / no-workflows, judged by push workflows on the base branch."""
        runs = await gh.list_workflow_runs(task.repo, branch=base, event="push", per_page=50)
        if not runs:
            return "no-workflows" if _age(task.status_changed_at) > 300 else "pending"

        by_sha: dict[str, list[dict]] = {}
        for run in runs:
            by_sha.setdefault(run["head_sha"], []).append(run)

        own = by_sha.get(task.merge_sha, [])
        if own and all(r.get("status") == "completed" and r.get("conclusion") in OK_CONCLUSIONS for r in own):
            return "deployed"
        # A newer commit whose workflows all passed also carries our change
        # (deploy workflows often cancel superseded runs, and a later deploy
        # makes up for a failed one).
        for sha, group in by_sha.items():
            if sha == task.merge_sha:
                continue
            if all(r.get("status") == "completed" and r.get("conclusion") in OK_CONCLUSIONS for r in group):
                if await gh.contains_commit(sha, task.merge_sha, repo=task.repo):
                    return "deployed"
        if any(r.get("conclusion") in FAILED_CONCLUSIONS for r in own):
            return "failed"
        if any(r.get("status") != "completed" for r in own):
            return "running"
        return "pending"

    async def on_stage(self, task: Task, reason: str) -> None:
        project = task.project
        result = await self.run_qa(task, project)
        metadata = dict(task.metadata_ or {})
        if result is not None:
            metadata["qa"] = {"ok": result.ok, "problems": result.problems[:20], "skipped": result.skipped}
        moved = await self.store.transition(
            task.id,
            TaskStatus.ON_STAGE,
            reason=reason,
            by="delivery",
            only_from={TaskStatus.DEPLOYING},
            metadata_=metadata,
        )
        if not moved:
            return

        screenshot = None
        if result is not None:
            await self.save_screenshots(task, result)
            screenshot = result.picture
            if result.skipped:
                await self.store.log(task.id, f"🧪 QA skipped: {result.skipped}", level="warning", agent="qa")
            elif result.ok:
                await self.store.log(task.id, f"🧪 QA: {len(result.pages)} page(s) OK", agent="qa")
            else:
                await self.store.log(
                    task.id,
                    "🧪 QA found problems on stage",
                    level="error",
                    details="\n".join(result.problems),
                    agent="qa",
                )
                await self.create_qa_fix(moved, result)
        main = await self.store.adopt_child_plan(moved)
        if main is not None:
            await self.store.log(main.id, f"🧪 #{moved.ticket_number} на stage — план проверки обновлён", agent="qa")
        if await self.hand_to_pm(moved, main or moved, broken=result is not None and not result.ok):
            return
        await notify.on_stage(moved, project, qa=result, screenshot=screenshot, main=main)

    async def hand_to_pm(self, landed: Task, root: Task, *, broken: bool) -> bool:
        """With the PM on, it accepts the main task first; the owner is called when it's done.

        True when the owner's notification is held back: the PM will check (or waits for the
        main task's other open follow-ups; the last one to land starts the check).
        """
        if broken or not pm.enabled(root) or not (root.project and root.project.stage_url):
            return False
        async with self.ctx.session_factory() as session:
            waiting = (await review.waiting_children(session, {root.id})).get(root.id, [])
        if waiting:
            await self.store.log(
                root.id,
                f"🕵️ #{landed.ticket_number} на stage; PM проверит, когда выкатятся "
                + ", ".join(f"#{t.ticket_number}" for t in waiting),
                agent=acceptor.AGENT,
            )
            await self.store.patch_metadata(root.id, lambda m: pm.hold_acceptance(m, landed.created_by))
            return True
        await self.store.patch_metadata(root.id, lambda m: pm.start_acceptance(m, landed.created_by))
        return True

    async def start_held_acceptance(self) -> None:
        """The PM waited for a follow-up that then failed or was cancelled: it checks what did land."""
        async with self.ctx.session_factory() as session:
            rows = await session.execute(
                select(Task).where(
                    Task.status == TaskStatus.ON_STAGE, cast(Task.metadata_, String).like(f'%"{pm.HELD}"%')
                )
            )
            held = [t for t in rows.scalars() if pm.HELD in (t.metadata_ or {})]
            waiting = await review.waiting_children(session, {t.id for t in held})
        for task in held:
            if not waiting.get(task.id):
                await self.store.patch_metadata(task.id, lambda m: pm.start_acceptance(m, m.get(pm.HELD)))

    async def run_qa(self, task: Task, project) -> qa.QAResult | None:
        if project is None or not project.stage_url:
            return None
        urls = qa.page_urls(project.stage_url, (task.metadata_ or {}).get("check_paths") or [], project.smoke_paths)
        return await qa.check_stage(urls)

    async def save_screenshots(self, task: Task, result: qa.QAResult) -> None:
        async with self.ctx.session_factory() as session:
            for page in result.pages:
                # A game playing itself is shown by its frames; any other page by how it looks once loaded.
                shots = [(f"{page.url} · {i}/{len(page.frames)}", frame) for i, frame in enumerate(page.frames, 1)]
                if not shots and page.screenshot:
                    shots = [(page.url, page.screenshot)]
                for name, content in shots:
                    session.add(TaskArtifact(task_id=task.id, kind="screenshot", name=name, content=content))
            await session.commit()

    async def create_qa_fix(self, task: Task, result: qa.QAResult) -> None:
        """Stage is shared, so fix forward: queue a follow-up task (never for a QA follow-up itself)."""
        if task.created_by == "qa":
            return
        async with self.ctx.session_factory() as session:
            session.add(
                Task(
                    title=f"Stage: ошибки после #{task.ticket_number}",
                    description="QA открыл stage после выкатки и нашёл проблемы:\n"
                    + "\n".join(f"- {p}" for p in result.problems)
                    + f"\n\nПредыдущее изменение: #{task.ticket_number} {task.title} ({task.pr_url or 'no PR'}).",
                    project_id=task.project_id,
                    repo=task.repo,
                    priority="high",
                    depends_on=[task.id],
                    parent_id=task.root_id,
                    created_by="qa",
                    status=TaskStatus.QUEUED,
                    metadata_=task.carried(),
                )
            )
            await session.commit()


# -- releases ---------------------------------------------------------------


async def _prod_verdict(ctx: WorkerContext, gh: GitHubClient, prs: list[dict]) -> tuple[bool, str | None, str | None]:
    """Did the merged release reach prod? (on_prod, problem, red checks for a fix task).

    A merge alone proves nothing: the prod branch's own workflows (build, migrate, deploy) run on the
    merge commit, and a release whose deploy failed must not be reported as shipped.
    """
    for entry in prs:
        sha = entry.get("sha")
        if not sha:
            continue
        merged_at = datetime.fromisoformat(entry["merged_at"]) if entry.get("merged_at") else None
        age = _age(merged_at) if merged_at else float("inf")
        runs = await gh.get_check_runs(sha, repo=entry["repo"])
        state, failed = summarize_checks(runs)
        if state == "failed":
            if await ctx.outage.reason(gh, entry["repo"], runs):
                return False, None, None
            if await ctx.outage.second_chance(gh, entry["repo"], failed):
                return False, None, None
            names = ", ".join(r.get("name", "") for r in failed)
            return False, f"Prod deploy of {entry['repo']}@{sha[:7]} failed: {names}", _describe_checks(failed)
        if state == "pending":
            if age > ctx.settings.ci_timeout:
                return False, f"Prod checks of {entry['repo']}@{sha[:7]} still running after {age // 60:.0f} min", None
            return False, None, None
        if state == "none" and age < PROD_CHECKS_WAIT:
            return False, None, None  # GitHub hasn't started the prod workflows yet
    return True, None, None


async def advance_release(ctx: WorkerContext, gh: GitHubClient, release_id) -> None:
    """Merge a pending release's stage→prod PRs once their checks pass."""
    async with ctx.session_factory() as session:
        release = await session.get(Release, release_id, with_for_update=True)
        if release is None or release.status != ReleaseStatus.PENDING:
            return
        project = await session.get(Project, release.project_id) if release.project_id else None
        prs = [dict(p) for p in (release.release_prs or [])]

        problem = red = None
        prod_red = False
        for entry in prs:
            if entry.get("merged"):
                continue
            pr = await gh.get_pr(entry["pr_number"], repo=entry["repo"])
            if pr.get("merged"):
                entry.update(merged=True, sha=pr.get("merge_commit_sha"))
                continue
            if pr.get("state") == "closed":
                problem = f"{entry['pr_url']} was closed"
                break
            runs = await gh.get_check_runs(pr["head"]["sha"], repo=entry["repo"])
            state, failed = summarize_checks(runs)
            if state == "failed":
                if await ctx.outage.reason(gh, entry["repo"], runs):
                    continue
                if await ctx.outage.second_chance(gh, entry["repo"], failed):
                    continue  # a flaky test: its next run decides
                problem = f"Checks failed on {entry['pr_url']}: " + ", ".join(r.get("name", "") for r in failed)
                red = _describe_checks(failed)
                break
            if state == "pending" or pr.get("mergeable") is None:
                continue
            if release.changelog is None and release.tasks and _age(release.created_at) < CHANGELOG_WAIT:
                continue  # the owner's message about the release carries it
            try:
                # A merge commit, not squash: squashing stage into main would make
                # every later stage→main PR conflict.
                merged = await gh.merge_pr(entry["pr_number"], merge_method="merge", repo=entry["repo"])
                entry.update(merged=True, sha=merged.get("sha"), merged_at=datetime.now(UTC).isoformat())
                if project is not None:
                    await scaffold.build_image(gh, entry["repo"], project.prod_branch, ctx.settings)
            except httpx.HTTPStatusError as exc:
                problem = f"Merge of {entry['pr_url']} refused: {exc.response.text[:300]}"
                break

        on_prod = False
        if not problem and all(p.get("merged") for p in prs):
            on_prod, problem, red = await _prod_verdict(ctx, gh, prs)
            prod_red = red is not None

        release.release_prs = prs
        if problem:
            release.status = ReleaseStatus.FAILED
            release.error = problem
        elif on_prod:
            release.status = ReleaseStatus.DEPLOYED
            release.production_deployed_at = datetime.now(UTC)
            try:
                await versions.tag(gh, release)
                await changelog.publish(gh, release)
            except httpx.HTTPError as exc:  # the release is out anyway; «Открыть» tags it later
                logger.warning("release %s: tagging failed: %s", release.version, exc)
        stopped = False
        if project is not None:
            was = project.autopilot
            autopilot.after_release(project, release, fixable=red is not None)
            stopped = was > 0 and project.autopilot == 0 and release.status == ReleaseStatus.FAILED
            if release.status == ReleaseStatus.DEPLOYED and project.autopilot > 0 and not scout.active(project):
                scout.request(project)  # the next batch starts now, not after the idle interval
        await session.commit()
        status, version = release.status, release.version
        task_ids = list(release.tasks or [])

    if project is None:
        return
    if status == ReleaseStatus.FAILED:
        fix = await _fix_release(ctx, project, release, red, prod=prod_red) if red else None
        await notify.release_failed(release, project, problem or "", autopilot_stopped=stopped, fix=fix)
    elif status == ReleaseStatus.DEPLOYED:
        released = []
        for task_id in task_ids:
            moved = await ctx.store.transition(
                task_id,
                TaskStatus.RELEASED,
                reason=f"release {version}",
                by="release",
                only_from={TaskStatus.ON_STAGE},
                release_id=release.id,
            )
            if moved:
                released.append(moved)
        await notify.released(release, project, released)
