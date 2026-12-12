"""A release's changelog: written once per release, newest first, shown with the version."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from autodev.core.claude import ClaudeResult
from autodev.core.config import Settings
from autodev.core.models import Release, ReleaseStatus, Task, TaskStatus
from autodev.worker import changelog
from autodev.worker.context import WorkerContext
from tests.fakes import FakeGitHub


class FakeRunner:
    calls: list[dict] = []
    result = ClaudeResult(ok=True, summary="", data={"changelog": "- **Поиск** — находит по имени"})

    def __init__(self, cwd, **kw) -> None:
        FakeRunner.calls.append(kw)

    async def run(self, prompt, **kw):
        FakeRunner.calls[-1]["prompt"] = prompt
        return FakeRunner.result


@pytest.fixture
def ctx(monkeypatch, session_factory):
    FakeRunner.calls = []
    monkeypatch.setattr(changelog, "ClaudeRunner", FakeRunner)
    gh = FakeGitHub()
    c = WorkerContext(settings=Settings(), session_factory=session_factory)
    monkeypatch.setattr(c, "github", lambda: gh)
    return c, gh


async def add(session_factory, *objs):
    async with session_factory() as s:
        s.add_all(objs)
        await s.commit()


async def test_writes_the_newest_release_first_and_publishes_it(ctx, session_factory, project) -> None:
    c, gh = ctx
    main = Task(title="Поиск", summary="Нашёл по имени", project_id="shop", status=TaskStatus.RELEASED)
    await add(session_factory, main)
    follow = Task(title="Поиск — доработка", project_id="shop", parent_id=main.id, status=TaskStatus.RELEASED)
    await add(session_factory, follow)
    old = Release(project_id="shop", version="v1", status=ReleaseStatus.DEPLOYED, tasks=[main.id],
                  created_at=datetime.now(UTC) - timedelta(days=1))  # fmt: skip
    new = Release(project_id="shop", version="v2", status=ReleaseStatus.DEPLOYED, tasks=[main.id, follow.id],
                  tag="v2", release_prs=[{"repo": "acme/shop", "pr_number": 1, "pr_url": "u"}])  # fmt: skip
    failed = Release(project_id="shop", version="v3", status=ReleaseStatus.FAILED, tasks=[main.id])
    empty = Release(project_id="shop", version="v4", status=ReleaseStatus.DEPLOYED, tasks=[])
    await add(session_factory, old, new, failed, empty)

    assert await changelog.next_request(c) == new.id
    await changelog.write(c, new.id)
    prompt = FakeRunner.calls[0]["prompt"]
    assert "### Поиск" in prompt and "Нашёл по имени" in prompt and "follow-up: Поиск — доработка" in prompt
    assert getattr(gh, "releases", None) == [("acme/shop", "v2", "- **Поиск** — находит по имени")]
    assert await changelog.next_request(c) == old.id

    FakeRunner.result = ClaudeResult(ok=False, summary="boom")
    await changelog.write(c, old.id)
    async with session_factory() as s:
        assert (await s.get(Release, old.id)).changelog == ""  # not tried again
    assert await changelog.next_request(c) is None
