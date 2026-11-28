# AutoDev dashboard

Mobile-first Next.js app: the owner's home (what waits for them, what the agents are on, what is done),
the task page with the live agent log and the check on stage, chats, projects and releases, settings.
Installable as a PWA (Safari → Share → Add to Home Screen).

```bash
npm ci
API_PROXY=http://localhost:8000 npm run dev      # proxies /api to a local AutoDev API
npm run lint && npx tsc --noEmit
```

## A sandbox to look at it

`e2e/seed.py` fills a database with a project's life in every state — tasks waiting for the owner, in the
works, on stage, failed, the scout's proposals, chats, releases. No worker runs there, so nothing moves by
itself and every button is safe to press. From the repo root:

```bash
createdb autodev_ui                                   # the seed refuses a database not named …_ui or …_test
export DATABASE_URL=postgresql+asyncpg://autodev:autodev@localhost:5432/autodev_ui
AUTODEV_ROLE=api AUTODEV_PORT=8011 GITHUB_TOKEN= uv run autodev start &     # migrates, serves the API
uv run --with pillow python dashboard/e2e/seed.py     # again whenever you want the first state back
(cd dashboard && API_PROXY=http://localhost:8011 npm run dev)
```

`e2e/smoke.py` walks the owner's main paths at phone size on that sandbox, in light and dark, and fails on
a missing screen or a console error (needs Python Playwright: `uv sync --extra qa`):

```bash
uv run python dashboard/e2e/smoke.py http://localhost:3000 /tmp/shots
```
