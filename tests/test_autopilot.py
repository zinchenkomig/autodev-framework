"""The autopilot: when a batch goes to prod by itself, the count-down and the stop; versions and opening one."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select

from autodev import autopilot, pm, scout, versions
from autodev.core.config import Settings, get_settings
from autodev.core.models import Project, Release, ReleaseStatus, Task, TaskStatus
from autodev.worker import autopilot as worker_autopilot
from autodev.worker import delivery as delivery_mod
from autodev.worker import scout as worker_scout
from autodev.worker.context import WorkerContext
from autodev.worker.delivery import advance_release
from tests.fakes import FakeGitHub, run

DONE_NOTHING = {"state": scout.DONE, "at": scout.now(), "found": 0}
DONE_SOME = {"state": scout.DONE, "at": scout.now(), "found": 5}


@pytest.fixture
def ctx(session_factory, monkeypatch):
    gh = FakeGitHub()
    gh.ahead_by["acme/shop"] = 3
    context = WorkerContext(settings=Settings(), session_factory=session_factory)
    monkeypatch.setattr(context, "forge", lambda: gh)
    context.gh = gh  # type: ignore[attr-defined]
    return context


@pytest.fixture(autouse=True)
def no_notifications(monkeypatch):
    calls = AsyncMock()
    for module in (delivery_mod.notify, worker_autopilot.notify):
        for name in ("released", "release_failed", "autopilot_stopped"):
            monkeypatch.setattr(module, name, getattr(calls, name))
    return calls


async def configure(session_factory, **fields) -> Project:
    async with session_factory() as s:
        project = await s.get(Project, "shop")
        for key, value in fields.items():
            setattr(project, key, value)
        await s.commit()
        return project


async def add(session_factory, status=TaskStatus.ON_STAGE, **kw) -> Task:
    async with session_factory() as s:
        t = Task(**{"title": "Задача", "project_id": "shop", "repo": "acme/shop", "status": status, **kw})
        s.add(t)
        await s.commit()
        return t


async def ready(session_factory) -> bool:
    async with session_factory() as s:
        return await autopilot.ready(s, await s.get(Project, "shop"))


async def releases(session_factory) -> list[Release]:
    async with session_factory() as s:
        return list((await s.execute(select(Release).order_by(Release.created_at))).scalars())


# ---------------------------------------------------------------------------
# When a batch is ready
# ---------------------------------------------------------------------------


async def test_ready_when_the_stage_limit_is_full(project, session_factory):
    await configure(session_factory, autopilot=3, stage_limit=2, scout_run=DONE_SOME)
    await add(session_factory)
    assert not await ready(session_factory)  # room left, and the scout still finds things
    await add(session_factory)  # unchecked by the owner: doesn't matter
    assert await ready(session_factory)


async def test_ready_when_the_scout_found_nothing_more(project, session_factory):
    await configure(session_factory, autopilot=3, scout_run=DONE_NOTHING)
    assert not await ready(session_factory)  # nothing on stage to release
    await add(session_factory)
    assert await ready(session_factory)


async def test_not_ready_when_off(project, session_factory):
    await configure(session_factory, autopilot=0, scout_run=DONE_NOTHING)
    await add(session_factory)
    assert not await ready(session_factory)


@pytest.mark.parametrize(
    "status", [TaskStatus.QUEUED, TaskStatus.IN_PROGRESS, TaskStatus.CI, TaskStatus.DEPLOYING, TaskStatus.PROPOSED]
)
async def test_waits_for_open_work_and_decisions(project, session_factory, status):
    await configure(session_factory, autopilot=3, scout_run=DONE_NOTHING)
    main = await add(session_factory)
    await add(session_factory, status=status, parent_id=main.id)  # a follow-up counts too
    assert not await ready(session_factory)


async def test_waits_for_the_pm_and_for_the_scout(project, session_factory):
    await configure(session_factory, autopilot=3, scout_run=DONE_NOTHING)
    task = await add(session_factory, metadata_={pm.ACCEPTANCE: {"state": pm.CHECKING}})
    assert not await ready(session_factory)
    async with session_factory() as s:
        (await s.get(Task, task.id)).metadata_ = {}
        await s.commit()
    assert await ready(session_factory)
    await configure(session_factory, scout_run={"state": scout.RUNNING, "at": scout.now()})
    assert not await ready(session_factory)


async def test_one_release_at_a_time(project, session_factory):
    await configure(session_factory, autopilot=3, scout_run=DONE_NOTHING)
    await add(session_factory)
    async with session_factory() as s:
        s.add(Release(project_id="shop", version="v", status=ReleaseStatus.PENDING, tasks=[]))
        await s.commit()
    assert not await ready(session_factory)


# ---------------------------------------------------------------------------
# Starting the release
# ---------------------------------------------------------------------------


async def test_tick_releases_and_drops_the_scouts_failed_tasks(ctx, project, session_factory):
    await configure(session_factory, autopilot=3, stage_limit=2)
    landed = await add(session_factory)
    failed = await add(session_factory, status=TaskStatus.FAILED, created_by=scout.AUTHOR)
    owners = await add(session_factory, status=TaskStatus.FAILED)
    await worker_autopilot.tick(ctx)

    [release] = await releases(session_factory)
    assert release.created_by == autopilot.AUTHOR and release.tasks == [landed.id]
    async with session_factory() as s:
        assert (await s.get(Task, failed.id)).status == TaskStatus.CANCELLED  # visible, retryable
        assert (await s.get(Task, owners.id)).status == TaskStatus.FAILED  # the owner's are theirs
    await worker_autopilot.tick(ctx)
    assert len(await releases(session_factory)) == 1


async def test_failed_scout_tasks_alone_dont_stall_it(ctx, project, session_factory):
    await configure(session_factory, autopilot=3, stage_limit=1)
    failed = await add(session_factory, status=TaskStatus.FAILED, created_by=scout.AUTHOR)
    await worker_autopilot.tick(ctx)
    assert await releases(session_factory) == []  # nothing to ship
    async with session_factory() as s:
        assert (await s.get(Task, failed.id)).status == TaskStatus.CANCELLED
        assert await scout.room(s, await s.get(Project, "shop")) == 1  # the scout can go on


async def test_a_release_that_cannot_start_stops_it(ctx, project, session_factory, no_notifications):
    ctx.gh.ahead_by["acme/shop"] = 0  # stage has nothing new
    await configure(session_factory, autopilot=3, scout_run=DONE_NOTHING)
    await add(session_factory)
    await worker_autopilot.tick(ctx)
    async with session_factory() as s:
        assert (await s.get(Project, "shop")).autopilot == 0
    no_notifications.autopilot_stopped.assert_awaited()


async def test_the_scout_files_straight_to_work_on_autopilot(project, session_factory):
    project = await configure(session_factory, scout=scout.PROPOSE, autopilot=1)
    assert scout.mode(project) == scout.AUTO
    project = await configure(session_factory, autopilot=0)
    assert scout.mode(project) == scout.PROPOSE


async def test_on_autopilot_the_scout_skips_the_interval(project, session_factory):
    context = WorkerContext(settings=Settings(), session_factory=session_factory)
    await configure(session_factory, scout=scout.AUTO, scout_run=DONE_SOME)
    assert await worker_scout.next_run(context) is None
    await configure(session_factory, autopilot=1)
    assert await worker_scout.next_run(context) == "shop"


# ---------------------------------------------------------------------------
# After the release: count down, stop, tag
# ---------------------------------------------------------------------------


async def pending_release(session_factory, gh: FakeGitHub, by: str = autopilot.AUTHOR, ok: bool = True) -> Release:
    gh.add_pr(number=7, head_sha="r1")
    gh.check_runs["r1"] = [run("test", conclusion="success" if ok else "failure")]
    gh.check_runs["merge7"] = [run("deploy")]  # the prod branch's deploy on the merge commit
    rel = Release(
        project_id="shop",
        version="2026.12.09-2",
        tasks=[],
        created_by=by,
        release_prs=[{"repo": "acme/shop", "pr_number": 7, "pr_url": "u", "merged": False}],
    )
    async with session_factory() as s:
        s.add(rel)
        await s.commit()
    return rel


async def test_deployed_release_counts_down_tags_and_starts_the_next_batch(ctx, project, session_factory):
    await configure(session_factory, autopilot=2, scout_run=DONE_NOTHING)
    rel = await pending_release(session_factory, ctx.gh)
    await advance_release(ctx, ctx.gh, rel.id)
    async with session_factory() as s:
        project = await s.get(Project, "shop")
        release = await s.get(Release, rel.id)
    assert project.autopilot == 1
    assert scout.last_run(project)["state"] == scout.REQUESTED
    assert release.tag == "v2026-12-09-2" and release.sha == "merge7"
    assert ctx.gh.tags == {"v2026-12-09-2": ("acme/shop", "merge7")}


async def test_the_owners_release_is_tagged_but_not_counted(ctx, project, session_factory):
    await configure(session_factory, autopilot=2)
    rel = await pending_release(session_factory, ctx.gh, by="dashboard")
    await advance_release(ctx, ctx.gh, rel.id)
    async with session_factory() as s:
        assert (await s.get(Project, "shop")).autopilot == 2
        assert (await s.get(Release, rel.id)).tag == "v2026-12-09-2"


async def test_failed_release_turns_it_off(ctx, project, session_factory, no_notifications):
    await configure(session_factory, autopilot=5)
    rel = await pending_release(session_factory, ctx.gh)
    ctx.gh.prs[7]["state"] = "closed"  # not something a task can fix
    await advance_release(ctx, ctx.gh, rel.id)
    async with session_factory() as s:
        assert (await s.get(Project, "shop")).autopilot == 0
    assert no_notifications.release_failed.await_args.kwargs["autopilot_stopped"] is True


# ---------------------------------------------------------------------------
# Versions
# ---------------------------------------------------------------------------


def test_tag_name():
    assert versions.tag_name("2026.03.17-1") == "v2026-03-17-1"


@pytest.fixture
async def cluster(monkeypatch, project, session_factory):
    settings = get_settings()
    monkeypatch.setattr(settings, "projects_org", "acme")
    monkeypatch.setattr(settings, "apps_domain", "apps.test")
    async with session_factory() as s:
        (await s.get(type(project), "shop")).stage_url = "https://shop.stage.apps.test"
        await s.commit()
    return settings


async def deployed_release(session_factory, **kw) -> Release:
    rel = Release(
        project_id="shop",
        version="2026.12.01-1",
        status=ReleaseStatus.DEPLOYED,
        tasks=[],
        release_prs=[{"repo": "acme/shop", "pr_number": 3, "pr_url": "u", "merged": True}],
        **kw,
    )
    async with session_factory() as s:
        s.add(rel)
        await s.commit()
    return rel


async def test_open_version_moves_preview_branch(client, project, session_factory, monkeypatch, cluster):
    import autodev.api.routes.projects as projects_mod

    gh = FakeGitHub()
    monkeypatch.setattr(projects_mod, "Forge", lambda settings: gh)
    rel = await deployed_release(session_factory, sha="abc123", tag="v2026-12-01-1")
    r = await client.post("/api/projects/shop/preview", json={"release_id": str(rel.id)})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["preview"]["version"] == "2026.12.01-1" and body["preview"]["sha"] == "abc123"
    assert body["preview_url"] == "https://shop-preview.stage.apps.test"
    assert gh.branches == {"preview": ("acme/shop", "abc123")}


async def test_an_old_release_is_tagged_when_opened(client, project, session_factory, monkeypatch, cluster):
    import autodev.api.routes.projects as projects_mod

    gh = FakeGitHub()
    gh.add_pr(number=3, merge_commit_sha="old3")
    monkeypatch.setattr(projects_mod, "Forge", lambda settings: gh)
    rel = await deployed_release(session_factory)
    assert (await client.post("/api/projects/shop/preview", json={"release_id": str(rel.id)})).status_code == 200
    assert gh.tags == {"v2026-12-01-1": ("acme/shop", "old3")} and gh.branches["preview"][1] == "old3"
    [listed] = (await client.get("/api/releases/", params={"project_id": "shop"})).json()
    assert listed["tag"] == "v2026-12-01-1" and listed["sha"] == "old3"


async def test_versions_open_only_where_the_cluster_deploys(client, project, session_factory, monkeypatch):
    import autodev.api.routes.projects as projects_mod

    monkeypatch.setattr(projects_mod, "Forge", lambda settings: FakeGitHub())
    rel = await deployed_release(session_factory, sha="abc123")
    assert (await client.get("/api/projects/shop")).json()["preview_url"] is None
    assert (await client.post("/api/projects/shop/preview", json={"release_id": str(rel.id)})).status_code == 409


async def test_autopilot_endpoint(client, project):
    r = await client.put("/api/projects/shop/autopilot", json={"releases": 50})
    assert r.status_code == 200 and r.json()["autopilot"] == 50
    assert (await client.get("/api/projects/shop")).json()["autopilot"] == 50
    # Saving the settings form doesn't touch it.
    current = (await client.get("/api/projects/shop")).json()
    assert (await client.put("/api/projects/shop", json={**current, "autopilot": 0})).json()["autopilot"] == 50
    assert (await client.put("/api/projects/shop/autopilot", json={"releases": 0})).json()["autopilot"] == 0
    assert (await client.put("/api/projects/shop/autopilot", json={"releases": -1})).status_code == 422


async def test_red_checks_on_stage_leave_it_on_with_a_fix(ctx, project, session_factory, no_notifications):
    await configure(session_factory, autopilot=5)
    rel = await pending_release(session_factory, ctx.gh, ok=False)
    await advance_release(ctx, ctx.gh, rel.id)
    async with session_factory() as s:
        assert (await s.get(Project, "shop")).autopilot == 5
        fix = (await s.execute(select(Task).where(Task.created_by == "release"))).scalar_one()
    assert no_notifications.release_failed.await_args.kwargs["fix"].id == fix.id


async def test_after_release_keeps_it_on_only_for_a_fixable_failure(ctx, project, session_factory):
    await configure(session_factory, autopilot=3)
    release = Release(
        project_id="shop", version="v", tasks=[], created_by=autopilot.AUTHOR, status=ReleaseStatus.FAILED
    )
    project = await configure(session_factory)
    autopilot.after_release(project, release, fixable=True)
    assert project.autopilot == 3
    autopilot.after_release(project, release)  # a closed PR, a refused merge: the owner looks
    assert project.autopilot == 0


async def test_leftover_proposals_are_taken_into_work(ctx, project, session_factory):
    # A proposal from before the autopilot: the scout and the release would both wait for it forever.
    await configure(session_factory, autopilot=3, scout_run=DONE_SOME)
    await add(session_factory)
    proposal = await add(session_factory, status=TaskStatus.PROPOSED, created_by=scout.AUTHOR)
    await worker_autopilot.tick(ctx)
    async with session_factory() as s:
        assert (await s.get(Task, proposal.id)).status == TaskStatus.QUEUED
    await configure(session_factory, autopilot=0)
    other = await add(session_factory, status=TaskStatus.PROPOSED, created_by=scout.AUTHOR)
    await worker_autopilot.tick(ctx)
    async with session_factory() as s:
        assert (await s.get(Task, other.id)).status == TaskStatus.PROPOSED  # off: the owner decides
