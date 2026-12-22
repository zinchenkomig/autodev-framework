"""GitLabClient and Forge: GitLab's answers in the callers' (GitHub's) vocabulary."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from autodev.core.config import Settings
from autodev.core.shell import git_env
from autodev.integrations import forge
from autodev.integrations.github import GitHubClient
from autodev.integrations.gitlab import GITLAB_URL, GitLabClient
from autodev.worker.delivery import summarize_checks

REPO = "group/shop"
API = "/api/v4/projects/group%2Fshop"


@pytest.fixture
def gitlab():
    """A client whose requests are answered from ``answers`` and remembered in ``sent``."""
    client = GitLabClient("t")
    client.answers, client.sent = {}, []

    def handle(request: httpx.Request) -> httpx.Response:
        path = request.url.raw_path.decode().split("?")[0]
        body = json.loads(request.content) if request.content else dict(request.url.params)
        client.sent.append((request.method, path.removeprefix(API), body))
        answer = client.answers.get((request.method, path.removeprefix(API)), (404, {"message": "404 Not Found"}))
        status, data = answer if isinstance(answer, tuple) else (200, answer)
        return httpx.Response(status, json=data)

    client._client = httpx.AsyncClient(base_url=f"{GITLAB_URL}/api/v4", transport=httpx.MockTransport(handle))
    return client


def mr(**kw) -> dict:
    return {
        "iid": 4,
        "web_url": f"{GITLAB_URL}/{REPO}/-/merge_requests/4",
        "state": "opened",
        "sha": "h1",
        "detailed_merge_status": "mergeable",
        "has_conflicts": False,
        "updated_at": datetime.now(UTC).isoformat(),
        **kw,
    }


async def pr(gitlab, **kw) -> dict:
    gitlab.answers[("GET", "/merge_requests/4")] = mr(**kw)
    return await gitlab.get_pr(4, REPO)


async def test_a_merge_request_reads_like_a_pull_request(gitlab) -> None:
    open_pr = await pr(gitlab)
    assert (open_pr["number"], open_pr["state"], open_pr["merged"], open_pr["mergeable"]) == (4, "open", False, True)
    assert open_pr["head"]["sha"] == "h1"
    merged = await pr(gitlab, state="merged", merge_commit_sha="m1", squash_commit_sha="s1")
    assert merged["merged"] and merged["merge_commit_sha"] == "m1"
    assert (await pr(gitlab, state="closed"))["state"] == "closed"
    assert (await pr(gitlab, has_conflicts=True))["mergeable_state"] == "dirty"
    assert (await pr(gitlab, detailed_merge_status="checking"))["mergeable"] is None


async def test_a_pipeline_that_has_not_started_yet_is_waited_for(gitlab) -> None:
    assert (await pr(gitlab, detailed_merge_status="ci_must_pass"))["mergeable"] is None
    old = (datetime.now(UTC) - timedelta(minutes=5)).isoformat()
    # It never comes: the merge is tried, and GitLab's refusal is shown to the owner.
    assert (await pr(gitlab, detailed_merge_status="ci_must_pass", updated_at=old))["mergeable"] is True


async def test_merging_keeps_a_release_branch(gitlab) -> None:
    gitlab.answers[("PUT", "/merge_requests/4/merge")] = mr(state="merged", merge_commit_sha="m1")
    assert await gitlab.merge_pr(4, repo=REPO, commit_title="x (#4)") == {"sha": "m1", "merged": True}
    assert gitlab.sent[-1][2]["squash"] and gitlab.sent[-1][2]["should_remove_source_branch"]
    await gitlab.merge_pr(4, merge_method="merge", repo=REPO)
    assert gitlab.sent[-1][2] == {"squash": False, "should_remove_source_branch": False}


def job(name: str, status: str, **kw) -> dict:
    return {"id": 1, "name": name, "status": status, "web_url": f"{GITLAB_URL}/{REPO}/-/jobs/1", **kw}


@pytest.mark.parametrize(
    ("jobs", "expected"),
    [
        ([job("test", "success"), job("image", "success")], "passed"),
        ([job("test", "success"), job("image", "running")], "pending"),
        ([job("test", "failed"), job("image", "skipped")], "failed"),
        ([job("lint", "failed", allow_failure=True)], "passed"),
        ([job("test", "canceled")], "failed"),
        ([job("deploy", "manual")], "passed"),
    ],
)
async def test_jobs_are_checks(gitlab, jobs, expected) -> None:
    gitlab.answers[("GET", "/pipelines")] = [{"id": 9, "ref": "r", "source": "push", "status": "x", "web_url": "u"}]
    gitlab.answers[("GET", "/pipelines/9/jobs")] = jobs
    checks = await gitlab.get_check_runs("h1", REPO)
    assert summarize_checks(checks)[0] == expected and {c["run_id"] for c in checks} == {9}


async def test_only_the_latest_pipeline_of_a_branch_counts_and_a_broken_config_is_a_red_check(gitlab) -> None:
    pipeline = {"ref": "stage", "source": "push", "web_url": "u"}
    gitlab.answers[("GET", "/pipelines")] = [
        {"id": 10, "status": "failed", **pipeline},
        {"id": 9, "status": "failed", **pipeline},
    ]
    gitlab.answers[("GET", "/pipelines/10/jobs")] = []
    gitlab.answers[("GET", "/pipelines/10")] = {"yaml_errors": "jobs config should contain a visible job"}
    (check,) = await gitlab.get_check_runs("h1", REPO)
    assert check["conclusion"] == "failure" and "visible job" in check["output"]["summary"]


async def test_history(gitlab) -> None:
    gitlab.answers[("GET", "/repository/merge_base")] = {"id": "abcdef0"}
    assert await gitlab.contains_commit("stage", "abcdef0", REPO) and await gitlab.contains_commit("stage", "abc", REPO)
    assert not await gitlab.contains_commit("stage", "1234567", REPO)
    gitlab.answers[("GET", "/repository/compare")] = {"commits": [{}, {}], "diffs": [{"new_path": "a.py"}]}
    assert await gitlab.compare("main", "stage", REPO) == {"ahead_by": 2, "files": [{"filename": "a.py"}]}


async def test_force_branch_makes_the_branch_anew(gitlab) -> None:
    gitlab.answers[("POST", "/repository/branches")] = {}
    await gitlab.force_branch("preview", "s1", REPO)  # there was none: 404 on delete is fine
    assert [m for m, *_ in gitlab.sent] == ["DELETE", "POST"]
    assert gitlab.sent[-1][2] == {"branch": "preview", "ref": "s1"}


async def test_files(gitlab) -> None:
    assert await gitlab.get_file("deploy/secrets.yaml", "stage", REPO) is None
    gitlab.answers[("GET", "/repository/files/deploy%2Fsecrets.yaml")] = {"content": "aGk=", "last_commit_id": "c0"}
    assert await gitlab.get_file("deploy/secrets.yaml", "stage", REPO) == ("hi", "c0")
    gitlab.answers[("POST", "/repository/commits")] = {"id": "c1"}
    assert await gitlab.put_file("a", "x", "m", "stage", REPO, sha="c0") == "c1"
    assert gitlab.sent[-1][2]["actions"][0]["action"] == "update"
    gitlab.answers[("GET", "/repository/tree")] = [{"path": "README.md"}]
    await gitlab.commit_files({"README.md": ("r", False), "run.sh": ("s", True)}, "m", "stage", REPO)
    assert [(a["action"], a["execute_filemode"]) for a in gitlab.sent[-1][2]["actions"]] == [
        ("update", False),
        ("create", True),
    ]


async def test_each_repo_goes_to_its_host() -> None:
    settings = Settings(AUTODEV_PROJECTS_ORG="Group", GITLAB_TOKEN="gl", GITHUB_TOKEN="gh")
    async with forge.Forge(settings) as both:
        assert isinstance(both.client("group/shop"), GitLabClient)
        assert isinstance(both.client("acme/shop"), GitHubClient)
        with pytest.raises(AttributeError):
            both.no_such_method  # noqa: B018


def test_commands_for_the_agents() -> None:
    url = f"{GITLAB_URL}/{REPO}/-/merge_requests/4"
    assert forge.diff_command(url) == "glab mr diff 4 -R group/shop"
    assert forge.diff_command("https://github.com/a/b/pull/1") == "gh pr diff https://github.com/a/b/pull/1"
    assert forge.log_command({"html_url": f"{GITLAB_URL}/{REPO}/-/jobs/7"}) == "glab ci trace 7 -R group/shop"
    github = "https://github.com/a/b/actions/runs/9/job/1"
    assert forge.log_command({"html_url": github}) == "gh run view 9 --log-failed"
    assert forge.log_command({"html_url": "https://ci/x"}) is None


def test_git_gets_the_credentials_of_both_hosts() -> None:
    env = git_env("gh-token", "gl-token", base={})
    assert env["GIT_CONFIG_COUNT"] == "2" and "gitlab.com" in env["GIT_CONFIG_KEY_1"]
    assert "gl-token" not in env["GIT_CONFIG_VALUE_1"] and env["GITLAB_TOKEN"] == "gl-token"
