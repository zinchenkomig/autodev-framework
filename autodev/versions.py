"""Versions: every release that reached prod, tagged in git, and one of them open beside stage.

A deployed release gets the tag ``v<version>`` (dots as dashes: ``v2026-12-09-1``) on the prod
branch's merge commit; the tag and the commit are kept on the ``Release``. «Открыть» moves the
branch ``preview`` of the project's repo to that commit. For repos the cluster deploys
(:func:`autodev.scaffold.deployed`) it runs branch ``preview`` at
``https://<repo>-preview.stage.<apps domain>`` with a fresh database (hetzner-gitops), so any
version can be looked at while stage and prod stay as they are. ``Project.preview`` says which
version is open: {"version", "sha", "at"}.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime

from autodev import scaffold
from autodev.core.config import Settings
from autodev.core.models import Project, Release, ReleaseStatus
from autodev.integrations.github import GitHubClient

logger = logging.getLogger(__name__)


class VersionError(Exception):
    pass


def tag_name(version: str) -> str:
    """``2026.12.09-1`` → ``v2026-12-09-1``: the style of the tags the projects already have."""
    return "v" + version.replace(".", "-")


async def tag(gh: GitHubClient, release: Release) -> None:
    """Tag the release's prod merge commit and remember both on *release* (the caller commits).

    The commit is the one AutoDev merged, or, for releases from before it kept it, the PR's.
    """
    if not release.release_prs:
        return
    entry = release.release_prs[0]
    sha = (
        release.sha
        or entry.get("sha")
        or (await gh.get_pr(entry["pr_number"], repo=entry["repo"])).get("merge_commit_sha")
    )
    if not sha:
        return
    name = tag_name(release.version)
    await gh.create_tag(name, sha, entry["repo"])
    release.tag, release.sha = name, sha


def preview_url(project: Project, settings: Settings) -> str | None:
    """Where an opened version runs; None if the cluster doesn't deploy this project."""
    repo = project.repo()
    if repo is None or not scaffold.deployed(repo["name"], settings):
        return None
    return scaffold.preview_url(repo["name"], settings)


async def open_version(gh: GitHubClient, project: Project, release: Release, settings: Settings) -> None:
    """Point branch ``preview`` at *release*'s commit; the cluster rolls it out (the caller commits)."""
    if preview_url(project, settings) is None:
        raise VersionError("Кластер не разворачивает этот проект: открыть версию негде")
    if release.project_id != project.id or release.status != ReleaseStatus.DEPLOYED:
        raise VersionError("Открыть можно только версию, которая дошла до прода")
    if not release.sha:
        await tag(gh, release)
    if not release.sha:
        raise VersionError("Не знаю коммит этой версии")
    repo = project.repo()["name"]
    await gh.force_branch(scaffold.PREVIEW_BRANCH, release.sha, repo)
    # The image of that commit was built when it reached prod; a dispatch makes sure (a cached rebuild).
    await scaffold.build_image(gh, repo, scaffold.PREVIEW_BRANCH, settings)
    project.preview = {"version": release.version, "sha": release.sha, "at": datetime.now(UTC).isoformat()}
