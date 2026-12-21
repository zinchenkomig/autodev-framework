"""develop(): real git against a local bare repo, fake Claude and GitHub."""

from __future__ import annotations

import subprocess
from pathlib import Path
from unittest.mock import AsyncMock

import httpx
import pytest

from autodev.core.claude import ClaudeResult
from autodev.core.config import Settings
from autodev.core.models import Project, Task, TaskStatus
from autodev.worker import developer as dev_mod
from autodev.worker.context import WorkerContext
from autodev.worker.developer import develop
from autodev.worker.workspace import Workspace, branch_name
from tests.fakes import FakeGitHub


def git(*args: str, cwd: Path) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


@pytest.fixture
def remote(tmp_path: Path) -> Path:
    """Bare 'origin' with main and stage branches."""
    bare = tmp_path / "origin.git"
    seed = tmp_path / "seed"
    git("init", "-q", "--bare", "-b", "main", str(bare), cwd=tmp_path)
    git("init", "-q", "-b", "main", str(seed), cwd=tmp_path)
    (seed / "README.md").write_text("hello\n")
    git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qam", "init", "--allow-empty", cwd=seed)
    git("add", "README.md", cwd=seed)
    git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "readme", cwd=seed)
    git("remote", "add", "origin", str(bare), cwd=seed)
    git("push", "-q", "origin", "main", "main:stage", cwd=seed)
    return bare


class FakeRunner:
    """Stands in for ClaudeRunner; `behaviour` edits the checkout."""

    calls: list[dict] = []
    behaviour = None
    result = ClaudeResult(ok=True, summary="Добавил файл", session_id="sess-1", num_turns=2)

    def __init__(self, cwd, model=None, effort=None, **kw) -> None:
        self.cwd = Path(cwd)
        self.model, self.effort = model, effort

    async def run(self, prompt, *, resume=None, on_log=None, should_cancel=None):
        FakeRunner.calls.append(
            {"prompt": prompt, "resume": resume, "cwd": self.cwd, "model": self.model, "effort": self.effort}
        )
        if FakeRunner.behaviour:
            FakeRunner.behaviour(self.cwd)
        return FakeRunner.result


class FakePM:
    """Stands in for the PM's ClaudeRunner (autodev.worker.brief)."""

    calls: list[dict] = []
    result = ClaudeResult(ok=True, summary="", data={"status": "done", "brief": "**Что и зачем** — поиск"})

    def __init__(self, cwd, **kw) -> None:
        FakePM.calls.append({"cwd": cwd, **kw})

    async def run(self, prompt, *, resume=None, on_log=None, should_cancel=None):
        FakePM.calls[-1]["prompt"] = prompt
        return FakePM.result


class FakeReviewer:
    """Stands in for the reviewer's ClaudeRunner (autodev.worker.reviewer); one result per look."""

    calls: list[dict] = []
    results: list[ClaudeResult] = []

    def __init__(self, cwd, **kw) -> None:
        FakeReviewer.calls.append({"cwd": cwd, **kw})

    async def run(self, prompt, *, resume=None, on_log=None, should_cancel=None):
        FakeReviewer.calls[-1]["prompt"] = prompt
        if FakeReviewer.results:
            return FakeReviewer.results.pop(0)
        return clean_review()


def clean_review() -> ClaudeResult:
    return ClaudeResult(ok=True, summary="Всё хорошо", data={"status": "done", "findings": []})


def write_and_commit(cwd: Path) -> None:
    (cwd / "feature.txt").write_text("new feature\n")
    git("add", "-A", cwd=cwd)
    git("-c", "user.name=a", "-c", "user.email=a@a", "commit", "-qm", "feat: add feature", cwd=cwd)


@pytest.fixture
def wired(monkeypatch, remote, tmp_path, session_factory, project):
    FakeRunner.calls = []
    FakeRunner.behaviour = write_and_commit
    FakeRunner.result = ClaudeResult(ok=True, summary="Добавил файл", session_id="sess-1", num_turns=2)
    monkeypatch.setattr(dev_mod, "ClaudeRunner", FakeRunner)
    FakePM.calls = []
    FakePM.result = ClaudeResult(ok=True, summary="", data={"status": "done", "brief": "**Что и зачем** — поиск"})
    monkeypatch.setattr(dev_mod.brief, "ClaudeRunner", FakePM)
    FakeReviewer.calls = []
    FakeReviewer.results = []
    monkeypatch.setattr(dev_mod.reviewer, "ClaudeRunner", FakeReviewer)

    class LocalWorkspace(Workspace):
        def __init__(self, root, task_id, repo, env):
            super().__init__(root, task_id, repo, env)
            self.url = str(remote)

    monkeypatch.setattr(dev_mod, "Workspace", LocalWorkspace)
    gh = FakeGitHub()
    ctx = WorkerContext(settings=Settings(AUTODEV_WORKDIR=str(tmp_path / "work")), session_factory=session_factory)
    monkeypatch.setattr(ctx, "github", lambda: gh)
    monkeypatch.setattr(dev_mod.notify, "failed", AsyncMock())
    monkeypatch.setattr(dev_mod.notify, "blocked", AsyncMock())
    return ctx, gh, remote


async def new_task(session_factory, **kw) -> Task:
    t = Task(
        **{
            "title": "Add feature",
            "project_id": "shop",
            "repo": "acme/shop",
            "status": TaskStatus.IN_PROGRESS,
            **kw,
            "metadata_": {"pm": False, **kw.get("metadata_", {})},
        }
    )
    async with session_factory() as s:
        s.add(t)
        await s.commit()
        await s.refresh(t)
    return t


async def reload(session_factory, task_id) -> Task:
    async with session_factory() as s:
        return await s.get(Task, task_id)


def test_branch_name() -> None:
    assert branch_name(12, "Добавь поиск: users & teams!") == "autodev/12-users-teams"
    assert branch_name(13, "Добавь поиск") == "autodev/13"
    assert branch_name(3, "Add search to Users page") == "autodev/3-add-search-to-users-page"


async def test_first_round_pushes_and_opens_pr(wired, session_factory) -> None:
    ctx, gh, remote = wired
    t = await new_task(session_factory)
    await develop(ctx, t.id, "developer-1")

    t = await reload(session_factory, t.id)
    assert t.status == TaskStatus.CI, t.error
    assert t.branch == branch_name(t.ticket_number, "Add feature")
    assert t.pr_number == 1 and t.session_id == "sess-1" and t.summary == "Добавил файл"
    assert "feature.txt" in git("ls-tree", "-r", "--name-only", t.branch, cwd=remote)
    assert gh.prs[1]["base_ref"] == "stage" and "Добавил файл" in gh.prs[1]["body"]
    assert "Add feature" in FakeRunner.calls[0]["prompt"] and FakeRunner.calls[0]["resume"] is None
    assert not Path(FakeRunner.calls[0]["cwd"]).exists()  # workspace cleaned up


async def test_test_plan_is_stored_and_put_into_pr(wired, session_factory) -> None:
    ctx, gh, _ = wired
    FakeRunner.result = ClaudeResult(
        ok=True,
        summary="Добавил поиск",
        session_id="sess-1",
        data={"test_plan": ["Открой /users", " ", "Введи «ann» — останется Ann"], "check_paths": ["/users"]},
    )
    t = await new_task(session_factory)
    await develop(ctx, t.id, "developer-1")

    t = await reload(session_factory, t.id)
    assert t.metadata_["test_plan"] == ["Открой /users", "Введи «ann» — останется Ann"]
    assert t.metadata_["check_paths"] == ["/users"]
    assert "### Как проверить на stage\n1. Открой /users\n2. Введи «ann»" in gh.prs[1]["body"]


async def test_agent_names_the_task_and_its_pr(wired, session_factory) -> None:
    ctx, gh, _ = wired
    FakeRunner.result = ClaudeResult(
        ok=True, summary="s", session_id="sess-1", data={"title": " «Поиск  по пользователям». "}
    )
    t = await new_task(session_factory)
    await develop(ctx, t.id, "developer-1")

    t = await reload(session_factory, t.id)
    assert t.title == "Поиск по пользователям" and gh.prs[1]["title"] == "Поиск по пользователям"
    assert t.branch == branch_name(t.ticket_number, "Add feature")  # named before the agent ran


async def test_owner_title_and_open_pr_keep_their_title(wired, session_factory) -> None:
    ctx, gh, _ = wired
    FakeRunner.result = ClaudeResult(ok=True, summary="s", session_id="sess-1", data={"title": "От агента"})
    mine = await new_task(session_factory, metadata_={"title_by_owner": True})
    await develop(ctx, mine.id, "developer-1")
    assert (await reload(session_factory, mine.id)).title == "Add feature"

    # A fix round on an open PR: the PR already carries the title.
    t = await new_task(session_factory)
    FakeRunner.result = ClaudeResult(ok=True, summary="s", session_id="sess-1")
    await develop(ctx, t.id, "developer-1")
    async with session_factory() as s:
        task = await s.get(Task, t.id)
        task.status = TaskStatus.IN_PROGRESS
        task.metadata_ = {"fix": {"kind": "ci", "details": "x"}}
        await s.commit()
    FakeRunner.result = ClaudeResult(ok=True, summary="s", session_id="sess-1", data={"title": "Другое"})
    FakeRunner.behaviour = lambda cwd: None
    await develop(ctx, t.id, "developer-1")
    assert (await reload(session_factory, t.id)).title == "Add feature"


async def test_new_test_plan_resets_owner_check(wired, session_factory) -> None:
    ctx, _, _ = wired
    FakeRunner.result = ClaudeResult(ok=True, summary="s", session_id="sess-1", data={"test_plan": ["Новый шаг"]})
    t = await new_task(session_factory)
    async with session_factory() as s:
        task = await s.get(Task, t.id)
        task.metadata_ = {"test_plan": ["Старый шаг"], "plan_checked": [0], "verified_at": "2026-10-12T00:00:00+00:00"}
        await s.commit()
    await develop(ctx, t.id, "developer-1")

    t = await reload(session_factory, t.id)
    assert t.metadata_["test_plan"] == ["Новый шаг"]
    assert "plan_checked" not in t.metadata_ and "verified_at" not in t.metadata_


async def test_follow_up_updates_the_main_task_plan(wired, session_factory) -> None:
    ctx, gh, _ = wired
    FakeRunner.result = ClaudeResult(
        ok=True, summary="s", session_id="sess-1", data={"test_plan": ["Открой stage", "Проверь фильтр"]}
    )
    main = await new_task(session_factory)
    async with session_factory() as s:
        m = await s.get(Task, main.id)
        m.status, m.metadata_ = TaskStatus.ON_STAGE, {"test_plan": ["Открой stage"], "plan_checked": [0]}
        await s.commit()
    child = await new_task(session_factory, parent_id=main.id)
    await develop(ctx, child.id, "developer-1")

    prompt = FakeRunner.calls[0]["prompt"]
    assert f"## Main task #{main.ticket_number}" in prompt and "1. Открой stage" in prompt
    child = await reload(session_factory, child.id)
    assert "test_plan" not in child.metadata_
    assert child.metadata_["root_plan"] == {"base": ["Открой stage"], "plan": ["Открой stage", "Проверь фильтр"]}
    assert "2. Проверь фильтр" in gh.prs[1]["body"]
    main = await reload(session_factory, main.id)
    assert main.metadata_["plan_checked"] == [0]  # changes only when the follow-up is on stage


async def test_uncommitted_changes_are_committed(wired, session_factory) -> None:
    ctx, gh, remote = wired

    def leave_files(cwd: Path) -> None:
        (cwd / "loose.txt").write_text("x")
        (cwd / "__pycache__").mkdir()
        (cwd / "__pycache__" / "m.pyc").write_text("junk")

    FakeRunner.behaviour = leave_files
    t = await new_task(session_factory)
    await develop(ctx, t.id, "developer-1")
    t = await reload(session_factory, t.id)
    assert t.status == TaskStatus.CI
    files = git("ls-tree", "-r", "--name-only", t.branch, cwd=remote)
    assert "loose.txt" in files and "__pycache__" not in files


async def test_no_changes_fails(wired, session_factory) -> None:
    ctx, gh, _ = wired
    FakeRunner.behaviour = None
    t = await new_task(session_factory)
    await develop(ctx, t.id, "developer-1")
    t = await reload(session_factory, t.id)
    assert t.status == TaskStatus.FAILED and "without committing" in t.error
    assert not gh.prs


async def test_follow_up_that_only_changes_the_plan_is_not_a_failure(wired, session_factory) -> None:
    ctx, gh, _ = wired
    FakeRunner.behaviour = None
    main = await new_task(session_factory, status=TaskStatus.ON_STAGE, metadata_={"test_plan": ["Старый шаг"]})
    child = await new_task(session_factory, parent_id=main.id)
    FakeRunner.result = ClaudeResult(ok=True, summary="s", session_id="s1", data={"test_plan": ["Новый шаг"]})
    await develop(ctx, child.id, "developer-1")
    child = await reload(session_factory, child.id)
    assert child.status == TaskStatus.DEPLOYING and child.merge_sha is None and not gh.prs

    same = await new_task(session_factory, parent_id=main.id)
    FakeRunner.result = ClaudeResult(ok=True, summary="s", session_id="s1", data={"test_plan": ["Старый шаг"]})
    await develop(ctx, same.id, "developer-1")
    assert (await reload(session_factory, same.id)).status == TaskStatus.FAILED


async def test_pr_is_opened_once_github_is_back(wired, session_factory, monkeypatch) -> None:
    ctx, gh, _ = wired
    monkeypatch.setattr(dev_mod, "PR_RETRY_SECONDS", (0, 0))
    create, request = gh.create_pr, httpx.Request("POST", "https://api.github.com/x")
    down = httpx.HTTPStatusError("down", request=request, response=httpx.Response(500, request=request))
    answers = [down, httpx.ConnectError("no route")]

    async def flaky(**kw):
        if answers:
            raise answers.pop(0)
        return await create(**kw)

    monkeypatch.setattr(gh, "create_pr", flaky)
    t = await new_task(session_factory)
    await develop(ctx, t.id, "developer-1")
    t = await reload(session_factory, t.id)
    assert t.status == TaskStatus.CI and t.pr_number == 1, t.error


async def test_session_out_of_time_wraps_up(wired, session_factory, monkeypatch) -> None:
    """The runner resumes a timed-out session with the developer's own wrap-up (commit what is there)."""
    ctx, _, _ = wired
    built = []
    original = FakeRunner.__init__

    def init(self, cwd, model=None, effort=None, **kw):
        built.append(kw)
        original(self, cwd, model, effort, **kw)

    monkeypatch.setattr(FakeRunner, "__init__", init)
    t = await new_task(session_factory)
    await develop(ctx, t.id, "developer-1")
    assert "ran out of time" in built[0]["wrap_up"] and "commit" in built[0]["wrap_up"]


async def test_blocked_agent_fails_with_reason(wired, session_factory) -> None:
    ctx, gh, _ = wired
    FakeRunner.behaviour = None
    FakeRunner.result = ClaudeResult(ok=False, blocked=True, summary="Нужен доступ к API ключу")
    t = await new_task(session_factory)
    await develop(ctx, t.id, "developer-1")
    t = await reload(session_factory, t.id)
    assert t.status == TaskStatus.FAILED and "API ключу" in t.error
    dev_mod.notify.blocked.assert_awaited()


async def test_rate_limit_requeues_and_pauses(wired, session_factory) -> None:
    from datetime import UTC, datetime, timedelta

    ctx, gh, _ = wired
    until = datetime.now(UTC) + timedelta(hours=2)
    FakeRunner.behaviour = None
    FakeRunner.result = ClaudeResult(ok=False, summary="limit", rate_limited_until=until)
    t = await new_task(session_factory)
    await develop(ctx, t.id, "developer-1")
    assert (await reload(session_factory, t.id)).status == TaskStatus.QUEUED
    assert ctx.paused_until == until and ctx.paused()


async def test_fix_round_resumes_session_on_same_branch(wired, session_factory) -> None:
    ctx, gh, remote = wired
    t = await new_task(session_factory)
    await develop(ctx, t.id, "developer-1")
    first = await reload(session_factory, t.id)

    async with session_factory() as s:
        task = await s.get(Task, t.id)
        task.status = TaskStatus.IN_PROGRESS
        task.metadata_ = {"fix": {"kind": "ci", "details": "test_x failed"}}
        await s.commit()

    def fix(cwd: Path) -> None:
        (cwd / "feature.txt").write_text("fixed\n")
        git("-c", "user.name=a", "-c", "user.email=a@a", "commit", "-qam", "fix: tests", cwd=cwd)

    FakeRunner.behaviour = fix
    await develop(ctx, t.id, "developer-1")
    t = await reload(session_factory, t.id)
    assert t.status == TaskStatus.CI and t.pr_number == first.pr_number and len(gh.prs) == 1
    assert FakeRunner.calls[-1]["resume"] == "sess-1"
    assert "test_x failed" in FakeRunner.calls[-1]["prompt"]
    assert "fix" not in t.metadata_
    assert git("show", f"{t.branch}:feature.txt", cwd=remote) == "fixed\n"


async def test_cancelled_while_running_keeps_cancelled(wired, session_factory, monkeypatch) -> None:
    ctx, gh, _ = wired
    t = await new_task(session_factory)
    original_run = FakeRunner.run

    async def run_then_cancel(self, prompt, **kw):
        result = await original_run(self, prompt, **kw)
        async with session_factory() as s:  # owner pressed Cancel meanwhile
            (await s.get(Task, t.id)).status = TaskStatus.CANCELLED
            await s.commit()
        return result

    monkeypatch.setattr(FakeRunner, "run", run_then_cancel)
    await develop(ctx, t.id, "developer-1")
    assert (await reload(session_factory, t.id)).status == TaskStatus.CANCELLED


async def test_pm_writes_a_brief_the_developer_follows(wired, session_factory) -> None:
    ctx, _, _ = wired
    async with session_factory() as s:
        project = await s.get(Project, "shop")
        project.principles = "- Меньше тапов"
        await s.commit()
    t = await new_task(session_factory, description="хочу поиск", metadata_={"pm": True})
    await develop(ctx, t.id, "developer-1")

    t = await reload(session_factory, t.id)
    assert t.status == TaskStatus.CI, t.error
    assert t.metadata_["brief"] == "**Что и зачем** — поиск"
    assert len(FakePM.calls) == 1
    assert "хочу поиск" in FakePM.calls[0]["prompt"] and "Меньше тапов" in FakePM.calls[0]["prompt"]
    assert "Edit" in FakePM.calls[0]["disallowed_tools"]
    prompt = FakeRunner.calls[0]["prompt"]
    assert "## Product brief from the PM" in prompt and "**Что и зачем** — поиск" in prompt
    assert "Меньше тапов" in prompt


@pytest.mark.parametrize(("created_by", "kept"), [("feedback", True), (None, False)])
async def test_pm_reads_a_principle_only_in_the_owners_correction(wired, session_factory, created_by, kept) -> None:
    ctx, _, _ = wired
    data = {"status": "done", "brief": "b", "principle": "Сначала общий вид, детали потом"}
    FakePM.result = ClaudeResult(ok=True, summary="", data=data)
    t = await new_task(session_factory, created_by=created_by, metadata_={"pm": True})
    await develop(ctx, t.id, "developer-1")

    principle = (await reload(session_factory, t.id)).metadata_.get("principle")
    expected = {"text": "Сначала общий вид, детали потом", "state": "proposed"}
    assert principle == (expected if kept else None)


async def test_pm_rating_picks_the_developer_tier(wired, session_factory) -> None:
    ctx, _, _ = wired
    FakePM.result = ClaudeResult(ok=True, summary="", data={"status": "done", "brief": "b", "complexity": "hard"})
    t = await new_task(session_factory, metadata_={"pm": True})
    await develop(ctx, t.id, "developer-1")

    t = await reload(session_factory, t.id)
    assert t.metadata_["complexity"] == "hard"
    pm_call, developer_call = FakePM.calls[0], FakeRunner.calls[0]
    assert (pm_call["model"], pm_call["effort"]) == ("claude-opus-5-6", "medium")  # the PM's own pick
    assert (developer_call["model"], developer_call["effort"]) == ("claude-opus-5-6", "xhigh")  # the hard tier


async def test_pm_off_fixes_and_qa_skip_the_brief(wired, session_factory) -> None:
    ctx, _, _ = wired
    off = await new_task(session_factory)  # metadata pm: False
    await develop(ctx, off.id, "developer-1")
    qa_fix = await new_task(session_factory, created_by="qa", metadata_={"pm": True})
    await develop(ctx, qa_fix.id, "developer-1")
    assert FakePM.calls == []
    assert "Product brief" not in FakeRunner.calls[0]["prompt"]

    # A retry keeps the brief it already has.
    again = await new_task(
        session_factory, metadata_={"pm": True, "brief": "старое ТЗ", "fix": {"kind": "retry", "details": "x"}}
    )
    await develop(ctx, again.id, "developer-1")
    assert FakePM.calls == [] and "старое ТЗ" in FakeRunner.calls[-1]["prompt"]


async def test_project_default_decides_when_the_task_does_not(wired, session_factory) -> None:
    ctx, _, _ = wired
    t = await new_task(session_factory)
    async with session_factory() as s:
        task = await s.get(Task, t.id)
        task.metadata_ = {}
        await s.commit()
    await develop(ctx, t.id, "developer-1")
    assert len(FakePM.calls) == 1  # the project's pm is on by default


async def test_failed_brief_does_not_stop_the_developer(wired, session_factory) -> None:
    ctx, _, _ = wired
    FakePM.result = ClaudeResult(ok=False, summary="boom")
    t = await new_task(session_factory, metadata_={"pm": True})
    await develop(ctx, t.id, "developer-1")
    t = await reload(session_factory, t.id)
    assert t.status == TaskStatus.CI and "brief" not in t.metadata_


async def test_pm_reads_the_owner_recent_corrections(wired, session_factory) -> None:
    ctx, _, _ = wired
    await new_task(
        session_factory,
        title="Пороги — доработка",
        description="иконка показывает ±, а проверка только вверх\n\n---\nFollow-up to #3 (x).",
        created_by="feedback",
        status=TaskStatus.ON_STAGE,
    )
    t = await new_task(session_factory, metadata_={"pm": True})
    await develop(ctx, t.id, "developer-1")
    assert "Asked for a change to «Пороги»: иконка показывает ±, а проверка только вверх" in FakePM.calls[0]["prompt"]


FINDING = {"kind": "edge-case", "where": "app.py:10", "problem": "Пустой список падает", "fix": "Вернуть []"}


def findings_review() -> ClaudeResult:
    return ClaudeResult(ok=True, summary="Есть баг", data={"status": "done", "findings": [FINDING]})


def append_and_commit(cwd: Path) -> None:
    with (cwd / "feature.txt").open("a") as f:
        f.write("change\n")
    git("add", "-A", cwd=cwd)
    git("-c", "user.name=a", "-c", "user.email=a@a", "commit", "-qm", "feat: change", cwd=cwd)


async def test_reviewer_findings_go_back_to_the_developer(wired, session_factory) -> None:
    ctx, _, remote = wired
    FakeRunner.behaviour = append_and_commit
    FakeReviewer.results = [findings_review(), clean_review()]
    t = await new_task(session_factory, description="Добавь фичу")
    await develop(ctx, t.id, "developer-1")

    t = await reload(session_factory, t.id)
    assert t.status == TaskStatus.CI, t.error
    first, second = FakeReviewer.calls
    assert "Добавь фичу" in first["prompt"] and "Добавил файл" in first["prompt"]
    assert "Edit" in first["disallowed_tools"] and "git diff origin/stage...HEAD" in first["prompt"]
    assert "Пустой список падает" in second["prompt"]  # the second look checks the first one's findings
    fix = FakeRunner.calls[1]
    assert fix["resume"] == "sess-1" and "app.py:10" in fix["prompt"] and "Вернуть []" in fix["prompt"]
    assert git("show", f"{t.branch}:feature.txt", cwd=remote) == "change\nchange\n"


async def test_review_stops_after_its_rounds(wired, session_factory) -> None:
    ctx, _, _ = wired
    FakeRunner.behaviour = append_and_commit
    FakeReviewer.results = [findings_review() for _ in range(3)]
    t = await new_task(session_factory)
    await develop(ctx, t.id, "developer-1")
    assert len(FakeReviewer.calls) == ctx.settings.review_rounds == 2
    assert len(FakeRunner.calls) == 3  # the task and a fix after each look
    assert (await reload(session_factory, t.id)).status == TaskStatus.CI


async def test_owner_feedback_round_is_reviewed_against_the_feedback(wired, session_factory) -> None:
    ctx, _, _ = wired
    t = await new_task(session_factory, metadata_={"fix": {"kind": "feedback", "details": "Сделай кнопку синей"}})
    await develop(ctx, t.id, "developer-1")
    assert "Сделай кнопку синей" in FakeReviewer.calls[0]["prompt"]


async def test_ci_fix_is_not_reviewed(wired, session_factory) -> None:
    ctx, _, _ = wired
    t = await new_task(session_factory, metadata_={"fix": {"kind": "ci", "details": "red"}})
    await develop(ctx, t.id, "developer-1")
    assert FakeReviewer.calls == []


async def test_failed_review_keeps_the_change(wired, session_factory) -> None:
    ctx, _, _ = wired
    FakeReviewer.results = [ClaudeResult(ok=False, summary="boom")]
    t = await new_task(session_factory)
    await develop(ctx, t.id, "developer-1")
    t = await reload(session_factory, t.id)
    assert t.status == TaskStatus.CI and t.summary == "Добавил файл"


async def test_failed_review_fix_keeps_the_change(wired, session_factory, monkeypatch) -> None:
    ctx, _, _ = wired
    FakeRunner.behaviour = append_and_commit
    FakeReviewer.results = [findings_review()]
    results = [FakeRunner.result, ClaudeResult(ok=False, summary="timeout")]
    original_run = FakeRunner.run

    async def run(self, prompt, **kw):
        FakeRunner.result = results.pop(0)
        return await original_run(self, prompt, **kw)

    monkeypatch.setattr(FakeRunner, "run", run)
    t = await new_task(session_factory)
    await develop(ctx, t.id, "developer-1")
    t = await reload(session_factory, t.id)
    assert t.status == TaskStatus.CI and t.summary == "Добавил файл"
    assert len(FakeReviewer.calls) == 1


async def test_out_of_time_keeps_work_and_continues(wired, session_factory, monkeypatch, remote) -> None:
    """A big change that outlives its session is pushed and continued, not thrown away (#397)."""
    ctx, gh, _ = wired
    timed_out = ClaudeResult(ok=False, summary="Timed out", session_id="sess-1", timed_out=True)
    blocked = ClaudeResult(ok=False, blocked=True, summary="Осталось поправить e2e", session_id="sess-1")
    results = [timed_out, blocked]
    original = FakeRunner.run

    async def run(self, prompt, **kw):
        FakeRunner.behaviour = write_and_commit if len(results) == 2 else None
        FakeRunner.result = results.pop(0)
        return await original(self, prompt, **kw)

    monkeypatch.setattr(FakeRunner, "run", run)
    t = await new_task(session_factory)
    await develop(ctx, t.id, "developer-1")
    t = await reload(session_factory, t.id)
    assert t.status == TaskStatus.QUEUED, t.error
    assert t.metadata_[dev_mod.CONTINUED] == 1 and t.metadata_["fix"]["kind"] == "continue"
    assert "feature.txt" in git("ls-tree", "-r", "--name-only", t.branch, cwd=remote)
    assert gh.prs == {}

    # The next round goes on from the pushed branch in the same session and opens the PR.
    monkeypatch.setattr(FakeRunner, "run", original)
    FakeRunner.behaviour = lambda cwd: (cwd / "more.txt").write_text("rest\n")
    FakeRunner.result = ClaudeResult(ok=True, summary="Готово", session_id="sess-1")
    async with session_factory() as s:
        (await s.get(Task, t.id)).status = TaskStatus.IN_PROGRESS
        await s.commit()
    await develop(ctx, t.id, "developer-1")
    t = await reload(session_factory, t.id)
    assert t.status == TaskStatus.CI and t.pr_number, t.error
    assert FakeRunner.calls[-1]["resume"] == "sess-1"
    files = git("ls-tree", "-r", "--name-only", t.branch, cwd=remote)
    assert "feature.txt" in files and "more.txt" in files
    assert dev_mod.CONTINUED not in t.metadata_


async def test_out_of_time_gives_up_after_continuations(wired, session_factory) -> None:
    ctx, _, _ = wired
    FakeRunner.behaviour = None
    FakeRunner.result = ClaudeResult(ok=False, summary="Timed out", session_id="sess-1", timed_out=True)
    t = await new_task(session_factory)
    async with session_factory() as s:
        (await s.get(Task, t.id)).metadata_ = {dev_mod.CONTINUED: dev_mod.MAX_CONTINUATIONS}
        await s.commit()
    await develop(ctx, t.id, "developer-1")
    assert (await reload(session_factory, t.id)).status == TaskStatus.FAILED
