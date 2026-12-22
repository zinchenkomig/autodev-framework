"""GitLab REST client with the interface (and the answers' shape) of the GitHub one.

The callers know one vocabulary, GitHub's: a merge request is a ``pr`` with ``number``, ``merged``,
``head.sha``; a pipeline's job is a check run; a pipeline is a workflow run. The translation is here.
"""

from __future__ import annotations

import base64
from datetime import UTC, datetime
from urllib.parse import quote

import httpx

GITLAB_URL = "https://gitlab.com"

#: GitLab is still deciding whether a merge request can be merged.
_UNDECIDED = {"unchecked", "checking", "preparing", "approvals_syncing", "ci_still_running"}
#: A just pushed merge request may "need a pipeline" only because its pipeline isn't there yet.
_PIPELINE_WAIT = 120
#: Statuses of jobs and pipelines that have ended -> GitHub's conclusion. Any other status: not over yet.
_ENDED = {
    "success": "success",
    "failed": "failure",
    "canceled": "cancelled",
    "skipped": "skipped",
    "manual": "neutral",
}
#: Why a failed job says nothing about the code -> GitHub's conclusion for the same.
_NOT_THE_CODE = {
    "job_execution_timeout": "timed_out",
    "runner_system_failure": "cancelled",
    "stuck_pending_no_matching_runners": "cancelled",
    "stuck_or_timeout_failure": "cancelled",
}


class GitLabClient:
    """Async GitLab REST API client; *repo* is always ``group/name``."""

    def __init__(self, token: str) -> None:
        self._client = httpx.AsyncClient(base_url=f"{GITLAB_URL}/api/v4", headers={"PRIVATE-TOKEN": token}, timeout=30)

    async def _call(self, method: str, repo: str, path: str = "", **kw) -> httpx.Response:
        response = await self._client.request(method, f"/projects/{quote(repo, safe='')}{path}", **kw)
        response.raise_for_status()
        return response

    async def _get(self, repo: str, path: str, **params):
        return (await self._call("GET", repo, path, params=params)).json()

    # -- merge requests ------------------------------------------------------

    async def create_pr(self, title: str, head: str, base: str = "main", body: str = "", repo: str = "") -> dict:
        payload = {"title": title, "source_branch": head, "target_branch": base, "description": body}
        # A release's source is the stage branch: merging must never delete it.
        payload["remove_source_branch"] = False
        return _pr((await self._call("POST", repo, "/merge_requests", json=payload)).json())

    async def get_pr(self, pr_number: int, repo: str = "") -> dict:
        return _pr(await self._get(repo, f"/merge_requests/{pr_number}"))

    async def find_open_pr(self, head: str, base: str, repo: str = "") -> dict | None:
        """Return the open merge request from branch *head* into *base*, if any."""
        found = await self._get(repo, "/merge_requests", state="opened", source_branch=head, target_branch=base)
        return _pr(found[0]) if found else None

    async def merge_pr(
        self, pr_number: int, merge_method: str = "squash", repo: str = "", commit_title: str | None = None
    ) -> dict:
        squash = merge_method == "squash"
        payload: dict = {"squash": squash, "should_remove_source_branch": squash}
        if commit_title:
            payload |= {"squash_commit_message": commit_title, "merge_commit_message": commit_title}
        merged = _pr((await self._call("PUT", repo, f"/merge_requests/{pr_number}/merge", json=payload)).json())
        return {"sha": merged["merge_commit_sha"], "merged": merged["merged"]}

    async def update_branch(self, pr_number: int, head_sha: str, repo: str = "") -> None:
        """Rebase the branch onto its base, if its head is still *head_sha*. Checks run anew."""
        if (await self.get_pr(pr_number, repo))["head"]["sha"] == head_sha:
            await self._call("PUT", repo, f"/merge_requests/{pr_number}/rebase")

    # -- branches, tags, history ----------------------------------------------

    async def create_branch(self, branch: str, sha: str, repo: str = "") -> None:
        await self._call("POST", repo, "/repository/branches", params={"branch": branch, "ref": sha})

    async def force_branch(self, branch: str, sha: str, repo: str = "") -> None:
        """Point *branch* at *sha*, creating it if needed. GitLab can't move a branch: it is made anew."""
        try:
            await self._call("DELETE", repo, f"/repository/branches/{quote(branch, safe='')}")
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code != 404:
                raise
        await self.create_branch(branch, sha, repo)

    async def create_tag(self, tag: str, sha: str, repo: str = "") -> None:
        """Tag commit *sha*. A tag already there is left as it is."""
        try:
            await self._call("POST", repo, "/repository/tags", params={"tag_name": tag, "ref": sha})
        except httpx.HTTPStatusError as exc:
            if "already exists" not in exc.response.text:
                raise

    async def create_release(self, tag: str, name: str, body: str, repo: str = "") -> None:
        """A release on an existing tag; one already there is left as it is."""
        try:
            await self._call("POST", repo, "/releases", json={"tag_name": tag, "name": name, "description": body})
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code != 409:
                raise

    async def compare(self, base: str, head: str, repo: str = "") -> dict:
        """What *head* has on top of *base*: ``ahead_by`` commits and the changed ``files``."""
        diff = await self._get(repo, "/repository/compare", **{"from": base, "to": head})
        return {
            "ahead_by": len(diff.get("commits") or []),
            "files": [{"filename": d["new_path"]} for d in diff.get("diffs") or []],
        }

    async def contains_commit(self, ref: str, sha: str, repo: str = "") -> bool:
        """True if commit *sha* is part of *ref*'s history."""
        common = await self._get(repo, "/repository/merge_base", **{"refs[]": [ref, sha]})
        return str(common.get("id") or "").startswith(sha)

    # -- repositories ----------------------------------------------------------

    async def create_repo(self, full_name: str, *, private: bool = True, description: str = "") -> str:
        """Create ``group/name`` with an initial commit on ``main``. Returns that commit."""
        group, name = full_name.split("/", 1)
        found = await self._client.get(f"/groups/{quote(group, safe='')}", params={"with_projects": False})
        found.raise_for_status()
        payload = {
            "path": name,
            "name": name,
            "namespace_id": found.json()["id"],
            "visibility": "private" if private else "public",
            "description": description,
            "initialize_with_readme": True,
            "default_branch": "main",
            "only_allow_merge_if_pipeline_succeeds": True,
            "remove_source_branch_after_merge": False,
        }
        created = await self._client.post("/projects", json=payload)
        created.raise_for_status()
        return (await self._get(full_name, "/repository/branches/main"))["commit"]["id"]

    async def get_file(self, path: str, ref: str, repo: str = "") -> tuple[str, str] | None:
        """``(content, last commit that changed it)`` of *path* at *ref*, or None if there is no such file."""
        try:
            data = await self._get(repo, f"/repository/files/{quote(path, safe='')}", ref=ref)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 404:
                return None
            raise
        return base64.b64decode(data["content"]).decode(), data["last_commit_id"]

    async def put_file(
        self, path: str, content: str, message: str, branch: str, repo: str = "", sha: str | None = None
    ) -> str:
        """Create *path* on *branch* (or update it: *sha* as :meth:`get_file` gave it). Returns the commit."""
        action = {"action": "update" if sha else "create", "file_path": path, "content": content}
        if sha:
            action["last_commit_id"] = sha
        return await self._commit([action], message, branch, repo)

    async def commit_files(self, files: dict[str, tuple[str, bool]], message: str, branch: str, repo: str = "") -> str:
        """Add or replace *files* (path -> (text, executable)) on *branch* in one commit. Returns the commit."""
        tree = await self._get(repo, "/repository/tree", ref=branch, recursive=True, per_page=100)
        existing = {entry["path"] for entry in tree}
        actions = [
            {
                "action": "update" if path in existing else "create",
                "file_path": path,
                "content": text,
                "execute_filemode": executable,
            }
            for path, (text, executable) in files.items()
        ]
        return await self._commit(actions, message, branch, repo)

    async def _commit(self, actions: list[dict], message: str, branch: str, repo: str) -> str:
        payload = {"branch": branch, "commit_message": message, "actions": actions}
        return (await self._call("POST", repo, "/repository/commits", json=payload)).json()["id"]

    # -- pipelines -------------------------------------------------------------

    async def get_check_runs(self, ref: str, repo: str = "") -> list[dict]:
        """The jobs of commit *ref*'s latest pipelines (one per branch or merge request), as check runs."""
        latest: dict[tuple, dict] = {}
        for pipeline in await self._get(repo, "/pipelines", sha=ref, per_page=50):  # newest first
            latest.setdefault((pipeline["ref"], pipeline["source"]), pipeline)
        checks = []
        for pipeline in latest.values():
            jobs = await self._get(repo, f"/pipelines/{pipeline['id']}/jobs", per_page=100)
            checks += [_check(job, pipeline["id"]) for job in jobs]
            if pipeline["status"] == "failed" and not any(job["status"] == "failed" for job in jobs):
                # No job to blame: .gitlab-ci.yml itself is broken.
                details = await self._get(repo, f"/pipelines/{pipeline['id']}")
                checks.append(
                    {
                        "id": pipeline["id"],
                        "run_id": pipeline["id"],
                        "name": "pipeline",
                        "status": "completed",
                        "conclusion": "failure",
                        "html_url": pipeline["web_url"],
                        "started_at": pipeline.get("created_at"),
                        "output": {
                            "summary": details.get("yaml_errors") or "The pipeline failed without running a job."
                        },
                    }
                )
        return checks

    async def get_annotations(self, check_run_id: int, repo: str = "") -> list[dict]:
        """GitHub says here that it refused a job over billing; the runners here are the owner's own."""
        return []

    async def rerun_failed_jobs(self, run_id: int, repo: str = "") -> None:
        await self._call("POST", repo, f"/pipelines/{run_id}/retry")

    async def list_workflow_runs(
        self,
        repo: str = "",
        *,
        branch: str | None = None,
        head_sha: str | None = None,
        event: str | None = None,
        per_page: int = 30,
    ) -> list[dict]:
        wanted = {"ref": branch, "sha": head_sha, "source": event}
        params = {key: value for key, value in wanted.items() if value}
        return [
            {
                "id": p["id"],
                "name": "pipeline",
                "head_sha": p["sha"],
                "html_url": p["web_url"],
                "created_at": p.get("created_at"),
                **_outcome(p["status"]),
            }
            for p in await self._get(repo, "/pipelines", per_page=per_page, **params)
        ]

    async def close(self) -> None:
        await self._client.aclose()


def _pr(mr: dict) -> dict:
    status = mr.get("detailed_merge_status")
    pipeline = mr.get("head_pipeline") or {}
    no_pipeline_yet = (
        status == "ci_must_pass" and pipeline.get("sha") != mr.get("sha") and _age(mr["updated_at"]) < _PIPELINE_WAIT
    )
    merged = mr["state"] == "merged"
    return {
        "number": mr["iid"],
        "html_url": mr["web_url"],
        "state": "open" if mr["state"] in ("opened", "locked") else "closed",
        "merged": merged,
        "merge_commit_sha": (mr.get("merge_commit_sha") or mr.get("squash_commit_sha") or mr["sha"])
        if merged
        else None,
        "mergeable": None if status in _UNDECIDED or no_pipeline_yet else True,
        "mergeable_state": "dirty" if mr.get("has_conflicts") or status == "conflict" else "clean",
        "head": {"sha": mr["sha"]},
    }


def _outcome(status: str) -> dict:
    ended = _ENDED.get(status)
    return {"status": "completed" if ended else "in_progress", "conclusion": ended}


def _check(job: dict, pipeline_id: int) -> dict:
    outcome = _outcome(job["status"])
    if outcome["conclusion"] == "failure":
        if job.get("allow_failure"):
            outcome["conclusion"] = "neutral"
        else:
            outcome["conclusion"] = _NOT_THE_CODE.get(job.get("failure_reason") or "", "failure")
    return {
        "id": job["id"],
        "run_id": pipeline_id,
        "name": job["name"],
        "html_url": job["web_url"],
        "started_at": job.get("started_at") or job.get("created_at"),
        "completed_at": job.get("finished_at"),
        **outcome,
    }


def _age(moment: str) -> float:
    return (datetime.now(UTC) - datetime.fromisoformat(moment)).total_seconds()
