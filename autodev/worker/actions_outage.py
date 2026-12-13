"""Jobs GitHub Actions refused to start (an unpaid bill, the spending limit): wait, don't fix.

Such a job ends as a plain ``failure`` seconds after its push, with no steps and no logs; only its
annotation says what happened. There is nothing to fix in the code, so the delivery loop keeps the
task (or the release) where it is and this module starts the jobs again every :data:`RETRY_SECONDS`
until GitHub runs them. The owner hears about it once per outage: only they can pay the bill.

It also gives a release's red checks one more run (:meth:`ActionsOutage.second_chance`): a flaky
test must not stop a release, and with it the autopilot.
"""

from __future__ import annotations

import logging
import re
from datetime import UTC, datetime, timedelta

from autodev import notify
from autodev.integrations.github import GitHubClient

logger = logging.getLogger(__name__)

RETRY_SECONDS = 10 * 60
#: No refused job for this long: the next one is a new outage, worth another message.
_OVER_AFTER = timedelta(hours=1)
_NOT_STARTED = "job was not started because"
_RUN_ID = re.compile(r"/actions/runs/(\d+)")


class ActionsOutage:
    """Remembers what it has seen, so a tick costs no requests for checks it already knows."""

    def __init__(self) -> None:
        self._refusals: dict[int, str | None] = {}  # check run id -> GitHub's reason; None: it did run
        self._restarted: set[int] = set()  # check run ids whose jobs were started again (under new ids)
        self._last_seen: datetime | None = None
        self._second: set[str] = set()  # workflow runs whose failed jobs ran once more (a rerun keeps the id)

    async def reason(self, gh: GitHubClient, repo: str, checks: list[dict]) -> str | None:
        """Why GitHub didn't start some of the failed *checks*, or None if they all ran.

        Starts the refused jobs again when it's time.
        """
        refused = []
        for check in checks:
            if check.get("conclusion") != "failure" or check.get("id") is None:
                continue
            if check["id"] not in self._refusals:
                self._refusals[check["id"]] = await self._refusal(gh, repo, check["id"])
            if self._refusals[check["id"]]:
                refused.append(check)
        if not refused:
            return None
        reason = self._refusals[refused[0]["id"]]
        await self._tell_owner(repo, reason)
        await self._restart(gh, repo, refused)
        return reason

    async def second_chance(self, gh: GitHubClient, repo: str, failed: list[dict]) -> bool:
        """Run the failed jobs once more, unless they already had their second run. True if started."""
        runs = {m.group(1) for c in failed if (m := _RUN_ID.search(c.get("details_url") or c.get("html_url") or ""))}
        fresh = runs - self._second
        for run_id in fresh:
            await gh.rerun_failed_jobs(int(run_id), repo=repo)
        self._second |= fresh
        return bool(fresh)

    @staticmethod
    async def _refusal(gh: GitHubClient, repo: str, check_id: int) -> str | None:
        messages = [a.get("message") or "" for a in await gh.get_annotations(check_id, repo=repo)]
        return next((m for m in messages if _NOT_STARTED in m), None)

    async def _tell_owner(self, repo: str, reason: str) -> None:
        now = datetime.now(UTC)
        new = self._last_seen is None or now - self._last_seen > _OVER_AFTER
        self._last_seen = now
        if new:
            logger.warning("GitHub Actions doesn't start jobs in %s: %s", repo, reason)
            await notify.actions_refused(repo, reason)

    async def _restart(self, gh: GitHubClient, repo: str, refused: list[dict]) -> None:
        runs: dict[str, list[dict]] = {}
        for check in refused:
            match = _RUN_ID.search(check.get("details_url") or check.get("html_url") or "")
            if match and check["id"] not in self._restarted:
                runs.setdefault(match.group(1), []).append(check)
        for run_id, checks in runs.items():
            if all(_age(check) >= RETRY_SECONDS for check in checks):
                await gh.rerun_failed_jobs(int(run_id), repo=repo)
                self._restarted.update(check["id"] for check in checks)


def _age(check: dict) -> float:
    ended = check.get("completed_at")
    return (datetime.now(UTC) - datetime.fromisoformat(ended)).total_seconds() if ended else RETRY_SECONDS
