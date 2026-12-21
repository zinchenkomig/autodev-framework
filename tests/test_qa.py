"""Stage QA: URL selection and a real headless-Chromium check against a local server."""

from __future__ import annotations

import asyncio
import http.server
import threading

import pytest

from autodev.worker import qa


def test_page_urls() -> None:
    urls = qa.page_urls("https://stage.app", ["/settings", "users?tab=1"], ["/", "/settings"])
    assert urls == ["https://stage.app/settings", "https://stage.app/users?tab=1", "https://stage.app/"]
    assert qa.page_urls("https://x.dev/sub/", [], []) == ["https://x.dev/sub/"]
    assert len(qa.page_urls("https://x", [f"/{i}" for i in range(10)], [])) == qa.MAX_PAGES


def test_result_ok_semantics() -> None:
    assert qa.QAResult(pages=[], skipped="no browser").ok
    bad = qa.QAResult(pages=[qa.PageResult(url="u", status=500, problems=["HTTP 500"])])
    assert not bad.ok and bad.problems == ["u: HTTP 500"]


PAGES = {
    "/": b"<html><body><h1>ok</h1></body></html>",
    "/broken": b"<html><body><script>throw new Error('boom')</script></body></html>",
}


# What Godot's Web export looks like to the check: its loader, a canvas, and #status until the first frame.
# This one starts in 0.3 s and, with ?autoplay, keeps drawing; {script} is what its "game script" does.
GAME = """<html><body><canvas id="canvas" width="390" height="844"></canvas><div id="status"></div><script>
function Engine() {{}}
setTimeout(() => {{
  document.getElementById('status').remove();
  {script}
  if (location.search.includes('autoplay')) {{
    const ctx = document.getElementById('canvas').getContext('2d');
    let frame = 0;
    setInterval(() => {{ ctx.clearRect(0, 0, 390, 844); ctx.fillText(String(frame++), 50, 100); }}, 20);
  }}
}}, 300);
</script></body></html>"""
STUCK = """<html><body><canvas id="canvas"></canvas><div id="status"><div id="status-notice">WebGL2 not
available</div></div><script>function Engine() {}</script></body></html>"""

PAGES |= {
    "/game/": GAME.format(script="").encode(),
    "/frozen/": GAME.replace("includes('autoplay')", "includes('never')").format(script="").encode(),
    "/script-error/": GAME.format(script="console.error('SCRIPT ERROR: Invalid call in main.gd');").encode(),
    "/stuck/": STUCK.encode(),
}


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        body = PAGES.get(self.path.split("?")[0])
        self.send_response(200 if body else 404)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(body or b"not found")

    def log_message(self, *args):
        pass


@pytest.fixture
def site():
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


async def test_check_stage_real_browser(site) -> None:
    pytest.importorskip("playwright")
    result = await qa.check_stage([f"{site}/", f"{site}/broken", f"{site}/missing"])
    if result.skipped:
        pytest.skip(result.skipped)
    ok, broken, missing = result.pages
    assert ok.problems == [] and ok.status == 200 and ok.screenshot.startswith(b"\x89PNG")
    assert any("boom" in p for p in broken.problems)
    assert missing.problems == ["HTTP 404"]
    assert not result.ok


@pytest.fixture
def quick_game(monkeypatch):
    monkeypatch.setattr(qa, "FRAME_GAP_MS", 200)
    monkeypatch.setattr(qa, "GAME_START_MS", 1_500)


async def test_a_game_is_watched_playing_itself(site, quick_game) -> None:
    pytest.importorskip("playwright")
    result = await qa.check_stage([f"{site}/game/"])
    if result.skipped:
        pytest.skip(result.skipped)
    game, run = result.pages
    assert game.game and game.problems == [] and not game.frames
    assert run.url == f"{site}/game/?autoplay" and run.problems == []
    assert len(run.frames) == qa.FRAMES and len(set(run.frames)) == qa.FRAMES  # the picture moves
    # The owner's message shows the game mid-run, not its first screen.
    assert result.ok and result.picture == run.frames[qa.FRAMES // 2]


async def test_a_game_that_does_not_play_is_a_problem(site, quick_game) -> None:
    pytest.importorskip("playwright")
    result = await qa.check_stage([f"{site}/frozen/", f"{site}/script-error/", f"{site}/stuck/"])
    if result.skipped:
        pytest.skip(result.skipped)
    assert result.problems == [
        f"{site}/frozen/?autoplay: the game stands still under ?autoplay: every frame of the run is the same",
        f"{site}/script-error/: console error: SCRIPT ERROR: Invalid call in main.gd",
        f"{site}/stuck/: the game didn't start in 1 s: WebGL2 not available",
    ]
    # A game is filmed once, and never one that doesn't start.
    assert [p.url for p in result.pages if p.frames] == [f"{site}/frozen/?autoplay"]


async def test_an_ordinary_page_is_not_a_game(site) -> None:
    pytest.importorskip("playwright")
    result = await qa.check_stage([f"{site}/"])
    if result.skipped:
        pytest.skip(result.skipped)
    (page,) = result.pages
    assert not page.game and result.picture == page.screenshot


async def test_a_browser_that_hangs_is_a_skipped_check_not_a_stuck_delivery(monkeypatch) -> None:
    pytest.importorskip("playwright")

    async def hang(*args):
        await asyncio.sleep(3600)

    monkeypatch.setattr(qa, "_check_pages", hang)
    monkeypatch.setattr(qa, "CHECK_TIMEOUT", 0.01)
    result = await qa.check_stage(["https://stage"])
    assert result.skipped == "the browser gave no result in 0.01 s" and result.ok


async def test_a_network_blip_on_the_host_is_tried_again(monkeypatch) -> None:
    monkeypatch.setattr(qa.asyncio, "sleep", lambda s: _noop())

    class Page:
        calls = 0

        async def goto(self, url, **kw):
            Page.calls += 1
            if Page.calls < 3:
                raise RuntimeError(f"Page.goto: net::ERR_NETWORK_CHANGED at {url}")
            return "response"

    assert await qa._goto(Page(), "https://stage") == "response" and Page.calls == 3

    class Down(Page):
        async def goto(self, url, **kw):
            raise RuntimeError("Page.goto: net::ERR_NAME_NOT_RESOLVED")

    with pytest.raises(RuntimeError, match="NAME_NOT_RESOLVED"):
        await qa._goto(Down(), "https://stage")  # a real failure is reported at once


async def _noop() -> None:
    return None
