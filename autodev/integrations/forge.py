"""Where a repository lives: GitLab for the projects group, GitHub for the repos not moved yet.

:class:`Forge` has the clients' interface and sends each call to the right one by its *repo*, so the
callers don't care. The rest are the addresses and the commands for the agents, which do differ.
"""

from __future__ import annotations

import inspect
import re

import httpx

from autodev.core.config import Settings, get_settings
from autodev.integrations.github import GitHubClient
from autodev.integrations.gitlab import GITLAB_URL, GitLabClient

_MR_URL = re.compile(rf"{re.escape(GITLAB_URL)}/(?P<repo>.+?)/-/merge_requests/(?P<number>\d+)")
_JOB_URL = re.compile(rf"{re.escape(GITLAB_URL)}/(?P<repo>.+?)/-/jobs/(?P<id>\d+)")


def on_gitlab(repo: str, settings: Settings | None = None) -> bool:
    group = (settings or get_settings()).projects_org
    return bool(group) and repo.split("/", 1)[0].lower() == group.lower()


def clone_url(repo: str) -> str:
    return f"{GITLAB_URL if on_gitlab(repo) else 'https://github.com'}/{repo}.git"


def compare_url(repo: str, base: str, head: str) -> str:
    if on_gitlab(repo):
        return f"{GITLAB_URL}/{repo}/-/compare/{base}...{head}"
    return f"https://github.com/{repo}/compare/{base}...{head}"


def view_command(pr_url: str) -> str:
    """How an agent reads a pull or merge request."""
    if match := _MR_URL.match(pr_url):
        return f"glab mr view {match['number']} -R {match['repo']}"
    return f"gh pr view {pr_url}"


def diff_command(pr_url: str) -> str:
    if match := _MR_URL.match(pr_url):
        return f"glab mr diff {match['number']} -R {match['repo']}"
    return f"gh pr diff {pr_url}"


def log_command(check: dict) -> str | None:
    """How an agent reads the log of a failed check or workflow run, if there is a command for it."""
    url = check.get("html_url") or check.get("details_url") or ""
    if match := _JOB_URL.match(url):
        return f"glab ci trace {match['id']} -R {match['repo']}"
    if url.startswith("https://github.com/") and (match := re.search(r"/actions/runs/(\d+)", url)):
        return f"gh run view {match[1]} --log-failed"
    return None


def error_text(exc: httpx.HTTPStatusError) -> str:
    """A refused request for the owner: who refused and what they said."""
    where = {"api.github.com": "GitHub", "gitlab.com": "GitLab"}.get(exc.request.url.host, exc.request.url.host)
    return f"{where}: {exc.response.status_code} {exc.response.text[:300]}"


class Forge:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._github: GitHubClient | None = None
        self._gitlab: GitLabClient | None = None

    def client(self, repo: str) -> GitHubClient | GitLabClient:
        if on_gitlab(repo, self._settings):
            self._gitlab = self._gitlab or GitLabClient(self._settings.gitlab_token)
            return self._gitlab
        self._github = self._github or GitHubClient(self._settings.github_token)
        return self._github

    def __getattr__(self, name: str):
        """Any method of the clients, called on the one that *repo* belongs to."""
        method = getattr(GitLabClient, name)  # AttributeError for a method neither has

        async def call(*args, **kwargs):
            bound = inspect.signature(method).bind(None, *args, **kwargs).arguments
            return await getattr(self.client(bound.get("repo") or bound["full_name"]), name)(*args, **kwargs)

        return call

    async def __aenter__(self) -> Forge:
        return self

    async def __aexit__(self, *args: object) -> None:
        for client in (self._github, self._gitlab):
            if client is not None:
                await client.close()
