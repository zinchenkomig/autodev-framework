"""Stage smoke check: open pages in headless Chromium, collect problems and screenshots.

Deterministic on purpose — it answers "does stage still load, and what does
the change look like", cheaply, after every deploy. Needs the ``qa`` extra
(``playwright``) and a Chromium build (``playwright install chromium``); without
them the check is skipped, never failed.

A game (Godot's Web export, see ``autodev/games.py``) is a single page that draws on a canvas, so
loading it proves little. It is checked as a game: the engine has to start, script errors in the
console count, and the game is opened once more with ``?autoplay`` — the template's switch that makes
it play itself — to see that the picture moves and to give the owner frames of a real run.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from urllib.parse import urljoin

logger = logging.getLogger(__name__)

MAX_PAGES = 4
PAGE_TIMEOUT_MS = 30_000
CHECK_TIMEOUT = 300  # seconds for the whole check
#: Errors of the host's network, not of stage: a pod starting on this node (CI runners, agents' containers)
#: adds an interface and Chromium aborts the load. Tried again, they pass.
_BLIPS = ("net::ERR_NETWORK_CHANGED", "net::ERR_CONNECTION_RESET", "net::ERR_CONNECTION_CLOSED")
_TRIES = 3
#: A game: the engine is 10 MB to download and compile before the first frame.
GAME_START_MS = 60_000
#: The run under ``?autoplay``: this many frames, this far apart — long enough to lose and start again.
FRAMES = 4
FRAME_GAP_MS = 2_500


@dataclass
class PageResult:
    url: str
    status: int | None
    problems: list[str] = field(default_factory=list)
    screenshot: bytes | None = None
    game: bool = False  # the page is a game: Godot's Web export
    frames: list[bytes] = field(default_factory=list)  # a game playing itself, frame after frame


@dataclass
class QAResult:
    pages: list[PageResult]
    skipped: str | None = None  # why QA didn't run

    @property
    def ok(self) -> bool:
        return self.skipped is not None or all(not p.problems for p in self.pages)

    @property
    def problems(self) -> list[str]:
        return [f"{p.url}: {problem}" for p in self.pages for problem in p.problems]

    @property
    def picture(self) -> bytes | None:
        """The one screenshot for the owner's message: a game in the middle of a run, else the first page."""
        for page in self.pages:
            if page.frames:
                return page.frames[len(page.frames) // 2]
        return next((p.screenshot for p in self.pages if p.screenshot), None)


def page_urls(stage_url: str, check_paths: list[str], smoke_paths: list[str]) -> list[str]:
    """Pages to visit: where the change is visible first, then the project's smoke pages."""
    base = stage_url if stage_url.endswith("/") else stage_url + "/"
    urls: list[str] = []
    for path in [*check_paths, *(smoke_paths or ["/"])]:
        path = path.strip()
        if not path:
            continue
        url = path if path.startswith(("http://", "https://")) else urljoin(base, path.lstrip("/"))
        if url not in urls:
            urls.append(url)
    return urls[:MAX_PAGES]


async def check_stage(urls: list[str]) -> QAResult:
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        return QAResult(pages=[], skipped="playwright is not installed")

    pages: list[PageResult] = []
    check = asyncio.create_task(_check_pages(async_playwright, urls, pages))
    done, _ = await asyncio.wait({check}, timeout=CHECK_TIMEOUT)
    if not done:
        # The delivery loop waits for this check, so a browser that hangs must not hold it. The
        # cancelled check isn't awaited: closing a hung browser can hang as well.
        check.cancel()
        logger.warning("QA skipped: no result in %s s", CHECK_TIMEOUT)
        return QAResult(pages=pages, skipped=f"the browser gave no result in {CHECK_TIMEOUT} s")
    try:
        check.result()
    except Exception as exc:  # browser missing, sandbox issues…
        logger.warning("QA skipped: %s", exc)
        return QAResult(pages=pages, skipped=f"browser unavailable: {str(exc).splitlines()[0][:200]}")
    return QAResult(pages=pages)


async def _check_pages(async_playwright, urls: list[str], pages: list[PageResult]) -> None:
    """Fill *pages* with what a phone-sized browser sees at *urls*."""
    async with async_playwright() as pw:
        browser = await pw.chromium.launch()
        try:
            context = await browser.new_context(
                viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True, has_touch=True
            )
            for url in urls:
                pages.append(await _check_page(context, url))
                # A game is filmed playing itself: once, and only one that starts.
                if pages[-1].game and not pages[-1].problems and not any(p.frames for p in pages):
                    pages.append(await _watch_autoplay(context, url))
        finally:
            await browser.close()


async def _check_page(context, url: str, frames: int = 0) -> PageResult:
    """Open *url* and look at it; a game is also filmed for *frames* frames once it has started."""
    page = await context.new_page()
    errors: list[str] = []
    console: list[str] = []
    page.on("pageerror", lambda exc: errors.append(f"JS error: {str(exc).splitlines()[0][:300]}"))
    page.on("console", lambda msg: console.append(msg.text.splitlines()[0][:300]) if msg.type == "error" else None)
    result = PageResult(url=url, status=None)
    try:
        response = await _goto(page, url)
        try:
            await page.wait_for_load_state("networkidle", timeout=5_000)
        except Exception:
            pass  # long-polling pages never go idle; the load event is enough
        result.status = response.status if response else None
        if result.status is not None and result.status >= 400:
            result.problems.append(f"HTTP {result.status}")
        result.game = await page.evaluate(_IS_GAME)
        if result.game and await _game_started(page, result):
            for _ in range(frames):
                await page.wait_for_timeout(FRAME_GAP_MS)
                result.frames.append(await page.screenshot(type="png"))
        result.screenshot = await page.screenshot(type="png")
    except Exception as exc:
        result.problems.append(f"failed to load: {str(exc).splitlines()[0][:300]}")
    finally:
        result.problems.extend(errors)
        if result.game:
            # An app's console is full of errors nobody reads; a game's holds its script errors.
            result.problems.extend(f"console error: {line}" for line in dict.fromkeys(console))
        await page.close()
    return result


# Godot's Web export: its loader and the canvas it draws on.
_IS_GAME = "typeof Engine === 'function' && document.querySelector('canvas') !== null"
# The export's page shows #status (a splash, then the reason if it can't start) and removes it on the first frame.
_GAME_STARTED = "document.getElementById('status') === null"
_GAME_NOTICE = "(document.getElementById('status-notice') || {}).innerText || ''"


async def _game_started(page, result: PageResult) -> bool:
    try:
        await page.wait_for_function(_GAME_STARTED, timeout=GAME_START_MS)
    except Exception:
        notice = " ".join((await page.evaluate(_GAME_NOTICE)).split())[:300]
        result.problems.append(
            f"the game didn't start in {GAME_START_MS // 1000} s" + (f": {notice}" if notice else "")
        )
        return False
    return True


async def _watch_autoplay(context, url: str) -> PageResult:
    """The game at *url* playing itself: frames of the run, and a problem if nothing moves in them."""
    result = await _check_page(context, url + ("&" if "?" in url else "?") + "autoplay", frames=FRAMES)
    if len(result.frames) == FRAMES and len(set(result.frames)) == 1:
        result.problems.append("the game stands still under ?autoplay: every frame of the run is the same")
    return result


async def _goto(page, url: str):
    for attempt in range(1, _TRIES + 1):
        try:
            return await page.goto(url, wait_until="load", timeout=PAGE_TIMEOUT_MS)
        except Exception as exc:
            if attempt == _TRIES or not any(blip in str(exc) for blip in _BLIPS):
                raise
            await asyncio.sleep(2 * attempt)
