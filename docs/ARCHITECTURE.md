# Architecture

## Processes

```
            phone
              │  dashboard (Next.js)          Telegram
              ▼                                  │ webhook
┌──────────────────────────┐                     ▼
│ API  (AUTODEV_ROLE=api)  │◄──────────── /api/webhooks/telegram
│ FastAPI, k8s             │
└────────────┬─────────────┘
             │ Postgres (tasks, projects, logs, releases)
┌────────────┴──────────────────────────────────────────────┐
│ Worker (AUTODEV_ROLE=worker), host systemd, full rights    │
│                                                            │
│  developer-1..N  ── claim (SKIP LOCKED) ── develop()       │
│                       checkout → PM brief → Claude →       │
│                       code review → push/PR                │
│  delivery        ── every 2×poll: CI → merge → stage → ✅  │
│                     + pending releases (stage→main merge)  │
│  pm              ── test on stage before the owner         │
│  scout           ── walk an idle project, file findings;   │
│                     autopilot: ship a ready batch to prod  │
│  planner         ── requested test-plan rebuilds           │
│  full diff       ── one compare link per task + follow-ups │
│  chat-1..N       ── answer the owner in chats (read-only)  │
└────────────────────────────────────────────────────────────┘
             │ GitLab / GitHub (polling)   │ Claude Agent SDK
```

## Code map

| path | what |
|---|---|
| `autodev/main.py` | entry point: migrations, seeding projects, start API and/or worker |
| `autodev/cli/` | `autodev start`, `autodev task …` |
| `autodev/core/models.py` | `Project`, `Task` (statuses), `Release`, chats, logs |
| `autodev/core/config.py` | env `Settings`, `autodev.yaml` schema |
| `autodev/core/claude.py` | `ClaudeRunner`: one SDK session, log streaming, structured result, rate limits, host guard |
| `autodev/core/leftovers.py` | remove what a session left behind: servers, databases, Docker containers with their volumes |
| `autodev/core/shell.py` | run a command or a script, git credentials |
| **Rules shared by the API and the worker** | |
| `autodev/claude_models.py` | each agent role's model and effort; the developer's by the PM's rating of the task |
| `autodev/pm.py` | the PM: per-task switch, the owner's history, acceptance states |
| `autodev/scout.py` | the scout: modes, kinds of findings, the stage limit |
| `autodev/scenarios.py` | the owner's main scenarios (`USE_CASES.md` of the repo) and the storyboard of them |
| `autodev/review.py` | the owner's check on stage: test-plan ticks, «verified», plan versions |
| `autodev/chats.py` | chat subjects: the agent's context and the actions it may propose |
| `autodev/release.py` | start a release: the stage→prod PR |
| `autodev/autopilot.py` | the autopilot: when a batch is ready for prod, the count-down of releases |
| `autodev/versions.py` | versions: release tags, opening one on the preview stage |
| `autodev/scaffold.py` | projects started from scratch: the deploy contract and the first task |
| `autodev/games.py`, `autodev/templates/game/` | games: the Godot template a new game's repository starts from |
| `autodev/secrets.py` | project secrets, sealed into the repo's `deploy/secrets.yaml` |
| `autodev/notify.py` | Telegram notifications |
| **Worker** | |
| `autodev/worker/loop.py` | slots, claiming; tasks, agent rows and chats left busy with nothing running (restart, lost round) are freed every tick |
| `autodev/worker/prompts.py` | every agent's system rules and prompts; `UI_RULES` is the one set of interface rules they share |
| `autodev/worker/developer.py` | one development round: checkout → (PM brief) → agent → code review → commit → push → PR |
| `autodev/worker/brief.py` | the PM's brief session |
| `autodev/worker/reviewer.py` | the code reviewer: a read-only session over the branch diff, its findings back to the agent |
| `autodev/worker/workspace.py` | per-task clone at `$AUTODEV_WORKDIR/tasks/<task id>`; `clone_stage` for read-only agents |
| `autodev/worker/delivery.py` | CI/merge/stage verification, fix rounds, release merging |
| `autodev/worker/actions_outage.py` | jobs GitHub refused to start (billing): tell the owner once, start them again |
| `autodev/worker/qa.py` | stage QA: a headless browser opens the changed pages, and watches a game play itself |
| `autodev/worker/cluster.py` | why a deploy didn't come up (for projects the cluster deploys) |
| `autodev/worker/acceptor.py` | the PM tests a main task on stage before the owner is notified |
| `autodev/worker/scout.py` | the scout's pass over a project |
| `autodev/worker/autopilot.py` | the autopilot's turn in the scout loop: start the release of a ready batch |
| `autodev/worker/planner.py` | rebuild a main task's test plan from the task, its follow-ups and stage |
| `autodev/worker/changelog.py` | a release's changelog: its big changes, for the versions list, Telegram and the release of the tag |
| `autodev/worker/full_diff.py` | one compare link for a task with its follow-ups |
| `autodev/worker/chat.py` | chat slots: one read-only Claude turn per owner message |
| `autodev/worker/store.py` | DB helpers of the loops: log, transitions, metadata, screenshots |
| **Outside** | |
| `autodev/integrations/forge.py` | where a repo lives: GitLab for the projects group (`AUTODEV_PROJECTS_ORG`), GitHub for the rest; sends each call there |
| `autodev/integrations/gitlab.py` | GitLab REST client; answers in the GitHub client's shape (merge request = PR, job = check run, pipeline = workflow run) |
| `autodev/integrations/github.py` | GitHub REST client |
| `autodev/integrations/telegram_bot.py` | the owner's bot: notifications, a task per message, `/tasks`, `/stage`, `/release` |
| `autodev/api/routes/` | REST API (`projects`, `tasks`, `releases`, `chats`, `agents`, …) |
| `dashboard/` | the Next.js dashboard |

## A task's life

1. **Created** from the dashboard, Telegram or the CLI. A project has exactly one repo; keep
   several apps (backend + frontend) in a monorepo so one task changes them together, in one PR.
2. **Claimed** by a free slot. The slot picks the highest priority first, then the oldest. A task is
   skipped while its project already runs `max_parallel` tasks or while a dependency is not merged yet.
3. **Develop**:
   - fresh partial clone; new branch `autodev/<n>-<slug>` from the base branch
     (or the existing branch for fix rounds)
   - repo `setup` script, e.g. OpenAPI client generation
   - first round of a task with the PM on (`autodev/pm.py`, `worker/brief.py`): a read-only PM session
     thinks the owner's request through — meaning, edge cases, where it lives in the UI, labels that
     match behaviour — and writes a brief (`metadata.brief`) from the code, the project's
     main scenarios and `principles` and the owner's recent follow-ups and chat questions. For the owner's
     follow-up it may also return the rule of their taste the correction shows (`metadata.principle`,
     `proposed`); the task page offers to remember it into the principles (`POST /api/tasks/{id}/principle`). It also rates the task
     simple / normal / hard (`metadata.complexity`): the developer's model and effort follow the rating
     (`autodev/claude_models.py`; every role's pick is in the dashboard's settings, the owner's pick on
     the task or project wins). A failed brief doesn't stop the round. The PM is on by default (`Project.pm`); a task opts out with `metadata.pm = false`
     (obvious tasks, or the owner wants to decide themselves); follow-ups inherit the main task's
     choice; QA fixes skip it
   - one Claude session with the system rules from `worker/prompts.py`. For a change a user sees
     they include the interface rules (`prompts.UI_RULES`: findable without instructions, shallow
     navigation, overview before details, a way back, one name per thing), shared with the PM, the reviewer and the scout, and
     the agent looks at its own screens in a phone-sized headless browser before it finishes
   - the session ends with `{status: done|blocked, summary}`. Out of time (`AUTODEV_CLAUDE_TIMEOUT`), it is
     resumed once for 10 minutes to commit what it has — `ClaudeRunner` does this for every agent
     (`wrap_up`: the PM returns a verdict from what it checked, others return what they have). If it still isn't done, the committed work is
     pushed to the branch (no PR yet) and the task goes back to `queued` with `metadata.fix = {kind:
     "continue"}`; the next round goes on from that branch, up to 2 times (`metadata.continued`)
   - code review (`worker/reviewer.py`) on the first round, owner feedback and retries — not on CI or
     conflict fixes: a read-only session with fresh context reads the branch diff against the request
     and the brief — edge cases, completeness, overbuilding, a simpler user flow, naming, tests — and
     returns findings. They go to the developer's session (resumed); then the reviewer looks again, up
     to `AUTODEV_REVIEW_ROUNDS` (2) times. A failed review or fix session doesn't stop the round
   - leftovers are committed; then push and open a PR to the base branch. The summary becomes the PR body.
     While the repo's host answers with errors, opening the PR is tried again for about 8 minutes
   - a follow-up that changed only the main task's test plan has nothing to merge: it goes straight to
     `deploying`, and delivery hands its plan over as for any other
4. **CI**: the delivery loop polls check runs on the PR head.
   - red checks → back to `queued` with `metadata.fix = {kind: "ci"}`. The next round resumes the
     same Claude session.
   - merge conflict → `kind: "conflict"`. The worker merges the base branch first and Claude
     resolves only if conflicts remain.
   - green checks, but both the PR and, since it branched off, the base branch bring migrations → the base
     branch is brought into the PR (GitLab: a rebase) and its checks run again: two migrations may claim the same place.
   - green checks, or no checks after a grace period → squash-merge.
   - jobs GitHub refused to start (an unpaid bill, the spending limit) look like red checks but aren't:
     the task waits, the owner is told once, and the jobs are started again every 10 minutes
     (`worker/actions_outage.py`). The same goes for stage deploys and releases.
   - a fix round that pushed no new commit (the agent found no fault: a runner died, a flaky test)
     gets the failed jobs run once more instead of another round on the same red run; the developer's
     pushed commit (`pushed_sha`) is what's judged, not a PR head its host hasn't updated yet.
   - a check that ended `cancelled` (its job ran into the time limit, the runner was lost) gave no verdict
     and is not green: its jobs run once more, and if they stop again it is a red check to fix. The same
     holds for a release's PRs and its prod commit.
   - `AUTODEV_MAX_FIX_ATTEMPTS` caps the fix rounds.
5. **Deploying**: the change counts as on stage when either
   - the repo's `version_url` reports a commit that contains the merge commit, or
   - (without `version_url`) every push workflow for that commit, or a newer commit containing it,
     succeeded on the base branch.

   A broken stage deploy (a failed deploy workflow, image build, migration or crash-looping app that
   contains the merge) becomes a high-priority fix task (`created_by="deploy"`) with the failed runs or
   logs; the task waits in `deploying` until the fix lands (its commit carries the change) and fails only
   if the fix fails or a deploy fix itself breaks stage. Otherwise stage would stay broken until the next
   release tripped over it.

   It fails after `AUTODEV_DEPLOY_TIMEOUT` (20 min); while that commit's workflows are still queued
   or running (a busy shared runner), after `AUTODEV_CI_TIMEOUT` (60 min) instead.
6. **On stage**: Telegram notification with the stage link and the summary.
   With the PM on for the main task (`autodev/pm.py`, `worker/acceptor.py`), the notification waits:
   once the main task and all its open follow-ups are on stage (and stage QA passed), delivery sets
   `acceptance.state = checking` on the main task. The `pm` loop clones the stage branch and runs one
   Claude session in headless Chromium at phone size, in two steps:
   1. *a newcomer* (`prompts.newcomer_walk`): it gets only what the owner asked — no brief, no
      developer's summary, no test plan — and tries to do what a user would come for, from the home
      page, without the code. The plan names every tap, so a session that has read it can't tell
      whether a user without it would find the way. Its goals, paths and stumbles go to the task log.
   2. *a tester* (`prompts.acceptance`, the same session resumed): it gets the rest, walks the plan,
      then tries what the plan doesn't (no data, wrong input, repeated taps, Back and reload), and
      checks the brief's criteria, the project's principles and the interface rules.

   It sends back what a user would trip on, not taste, and saves screenshots (task artifacts `PM: …`).
   - accepted → the owner is notified («PM проверил и принял»)
   - issues → one follow-up `created_by=pm` with all of them (`fixing`); its landing starts the test
     again. After `pm.MAX_FIXES` (3) such rounds the owner is notified with what is left (`concerns`).
     Any other follow-up landing starts the count over.
   - unchecked (stage is down, a login it doesn't have) or the session fails → `failed`: the owner is
     notified that nobody looked
   While `checking`, the main task isn't in «Ждут вас» (it stands in «В работе»). A change that lands while other follow-ups of
   the task are still open is held (`metadata.acceptance_held`): the check starts when the last of them
   lands — or fails or is cancelled, so the owner always hears about what did land.
7. **Release**: `POST /api/projects/{id}/release`.
   - opens the stage→prod PR
   - the delivery loop merges it with a merge commit once its checks pass. A squash here would
     make the next stage→main PR conflict.
   - then the tasks become `released`, and the release becomes a version: the tag `v<version>`
     (`v2026-12-09-1`) on the prod merge commit, kept in `Release.tag` / `Release.sha` (see Versions).
   - red checks are run once more (`ActionsOutage.second_chance`: a flaky test). Red again → the release fails,
     and a high-priority task (`created_by="release"`) fixes stage's checks; an autopilot release that failed this
     way leaves the autopilot on, so the next batch goes once the fix lands. Other failures turn it off.

## Owner actions

- **Cancel**: allowed in queued, in_progress or ci. A running Claude session is stopped within ~5 s.
- **Retry**: allowed in failed or cancelled. The previous error is passed to the agent.
  A task that is merged already (its stage deploy failed) goes back to `deploying`: stage is checked again.
- **Feedback**:
  - before merge — another round on the same PR
  - after merge — a follow-up task that depends on the original
- **Ticks across versions**: a new plan (developer, rebuild) or a follow-up landing on stage starts the
  check over, but a step whose text was ticked before is shown as «Проверено в прошлой версии»
  (`plan_earlier`): visible, but it doesn't count toward «проверено» until ticked again, since the
  new code may have broken it.
- **Rebuild the test plan** («Ещё» → «Пересобрать план проверки» on the task page, `POST /api/tasks/{id}/plan/refresh`,
  `autodev task refresh-plan <n>…`): main tasks on stage or released. The plan normally grows as
  follow-ups land; a rebuild is for when it didn't (tasks from before one-plan-per-task, bugs or
  changes in that mechanism). The `planner` loop clones the stage branch of every repo the task and
  its landed follow-ups changed, and a read-only Claude session writes the whole plan again. The new
  plan starts the check over; on failure the old plan stays. A follow-up landing meanwhile keeps
  its new steps.
- **Pause everything**: toggle the `developer` agent off in the dashboard (pauses the planner, the PM's acceptance and the scout too; chats keep answering).

## Scout

The scout writes tasks instead of following them (`autodev/scout.py`, `autodev/worker/scout.py`).
The `scout` loop runs one read-only session at a time: a clone of the stage branch, a phone-sized browser
on stage, and structured findings, each with evidence. A finding without evidence, or titled like a task
the project already has, is dropped; a run files at most `MAX_FINDINGS`.

It shapes the product towards the owner's idea of it (`Project.idea`: «Идея продукта» in the project's
settings; a project started from scratch is created with it). Every agent gets the
idea in its prompt; the scout measures the product against it. A finding's kind (`scout.KINDS`) says what
it is: `bug`, `ux`, `feature` (the idea needs it and the product doesn't do it yet — never a new direction),
`simplify` (the product is better without it), `tests`, `debt` (code a person can't easily read or change).

The owner's main scenarios (`autodev/scenarios.py`: `USE_CASES.md` at the root of the project's repository —
steps, the data they need, acceptance criteria) go into every agent's prompt next to the idea, read from the
agent's own checkout (`prompts._owner_notes`). The scout walks each one end to end on stage before the rest
of the app; a gap against a criterion comes first, and stage without the data a scenario needs (dozens of
series, a long history) is its first finding: give stage that data. Chats, the planner and the changelog
don't get them.

The scout also returns each scenario as walked (`scenarios` of its result: steps with a caption and a
screenshot, a verdict `ok` / `gaps`, a note). A run that returns them replaces the project's storyboard
(`Project.storyboard`, its screenshots in `scenario_shots`, `GET /api/projects/{id}/shots/{shot}`), shown on
the project page («Главные сценарии»). The first storyboard after a release (by the latest version in prod)
goes to the owner's Telegram with the autopilot on too (`notify.storyboard`): they see what the agents see
after every release instead of finding a drift several releases later.

- **Mode** (`Project.scout`): `propose` files findings as `proposed`, which `claim()` never picks up, until
  the owner approves (`queued`) or rejects them (`cancelled`, the reason in `metadata["scout"]["rejected"]`).
  `auto` files them straight as `queued`. `off` runs only from the dashboard's button, and proposes.
- **When**: a project is due when nothing is open, the PM isn't checking anything, there is room under
  the limit and `AUTODEV_SCOUT_INTERVAL` has passed (`AUTODEV_SCOUT_IDLE_INTERVAL` after a run that found
  nothing).
- **Batches** (`propose`): runs follow one another without the interval while each finds all it was asked
  for and there is room (`scout_run["collecting"]`). Then the owner gets the whole batch in one message, and
  no new batch starts while any proposal waits for a decision. The button skips all of that except the limit. Pausing the developers pauses the scout.
- **The brake** (`Project.stage_limit`, default 10): tasks `on_stage`, open or `proposed`, follow-ups included,
  plus the scout's own `failed` ones. The scout never files past it; it doesn't hold back the owner's tasks.
  Without the autopilot releases stay with the owner, so an unattended project fills up to the limit and stops.
- **Memory**: the prompt lists the project's recent tasks and rejections. Rejections also go to
  `pm.history`, so the PM learns from them too.
- Scout tasks are `low` priority and go through the usual pipeline (the PM's brief and acceptance included).
- The last run is in `Project.scout_run` (`requested`, `running`, `done`, `failed`). A rate limit or a
  restart leaves it `requested`, so it runs again.

## Autopilot

The owner lets autodev ship on its own (`autodev/autopilot.py`, `autodev/worker/autopilot.py`):
`Project.autopilot` is how many releases it may still start (0: off; «Автопилот» on the project page,
`PUT /api/projects/{id}/autopilot {"releases": N}`).

- **The scout** works as `auto` whatever `Project.scout` says (`scout.mode`), and after a run that found
  something it doesn't wait `AUTODEV_SCOUT_INTERVAL` (after one that found nothing it still waits the idle interval).
- **Ready** (`autopilot.ready`): nothing open (queued/in_progress/ci/deploying, follow-ups included), nothing
  `proposed`, the PM isn't checking, no release is pending, something is `on_stage`, and either the stage
  limit is full or the scout's last run found nothing. The owner's ticks and «Проверено» are not waited for.
- **Release**: the scout loop calls `worker/autopilot.tick` before it picks a project, so it pauses with the scout
  (the owner's pause, Claude's limit, a pending update). It cancels the scout's own `failed` tasks (they'd hold the
  limit forever; the reason says so, Retry brings them back) and calls `start_release(..., by="autopilot")`.
  If only such failed tasks fill the limit, it cancels them and the scout goes on. `proposed` tasks left from
  before the autopilot are queued first ("Автопилот: предложение скаута взято в работу"): nobody decides them
  now, and both the scout and `ready` wait while any is there.
- **Prod**: after the merge a release stays `pending` until the checks on its prod-branch merge commit
  (build, migrate, deploy) pass (none within 3 min = nothing to wait for); red after one rerun → `failed` with a
  «не выкатился на прод» fix task, so a merge is never reported as shipped by itself.
- **After**: `advance_release` counts an autopilot release down once it is deployed and asks the scout for
  the next batch at once; a failed one sets `autopilot = 0` and the Telegram message says the autopilot is off.
  A release that can't even start (nothing new on stage) also switches it off.
- **Resources**: Claude's rate limit pauses every loop (`WorkerContext.pause`), so the autopilot goes on exactly
  while there is subscription left.

## Notifications

`autodev/notify.py` sends the owner's Telegram messages. While a project's autopilot is on, its task messages
(on stage, the PM's verdict, failed, blocked, the scout's batch) are not sent: the owner hears about each
release with its changelog, and about whatever stops the autopilot (a failed release, a GitHub billing stop).

## Versions

Every deployed release (the owner's or the autopilot's) is tagged `v<version>` with dots as dashes on the prod
merge commit (`autodev/versions.py`; `Release.tag`, `Release.sha`). On the project page «Версии» lists them.
Each release gets a changelog (`worker/changelog.py`, `Release.changelog`): a PM session without tools turns the
titles and summaries of its tasks into 3-7 big changes. It starts with the release, which waits for it up to
`CHANGELOG_WAIT` (10 min) so the owner's message carries it, and becomes the release of the tag. Releases
from before it get one, newest first.
«Открыть» (`POST /api/projects/{id}/preview {"release_id"}`) force-moves the branch `preview` of the project's
repo to that commit (a release from before tags is tagged then); its pipeline builds the image; `Project.preview`
= `{version, sha, at}`. Only for repos the cluster deploys (`scaffold.deployed`): hetzner-gitops runs branch
`preview` at `https://<repo>-preview.stage.<AUTODEV_APPS_DOMAIN>` with a fresh database, from `deploy/values.yaml`,
`values-stage.yaml`, `values-preview.yaml` and `secretEnv.preview`. Stage and prod don't change. Setting a stage
secret also seals it for `p-<repo>-preview` (`autodev/secrets.py`), so a version gets stage's secrets.

## Games

A game is a project whose repository is a Godot project (`autodev/games.py`). «Создать игру» in the new-project
form (`new_repo.game`) creates the repo as «Создать с нуля» does and then commits the template
(`autodev/templates/game/`) to the stage branch, so the first task («Прототип игры»,
`scaffold.game_task_description`) builds the game instead of the setup:

- a Godot 4 project for a phone: portrait 720×1280 stretched to any screen, one-finger input, the Compatibility
  renderer; a Web export preset without threads, so it runs in mobile Safari and Chrome with no special headers;
- `balance.json` with every tunable number, the rules apart from drawing (`scripts/game.gd`), GUT tests of them;
- `?autoplay`: the game plays itself, for checks and screenshots;
- `Dockerfile`: tests, then the Web export, served by nginx under the deploy contract (`PORT`, `/healthz`,
  `/version`); the merge request's CI is that same build;
- `.godot-version` and `godot.sh`: the pinned Godot, downloaded on first use into `~/.cache/godot-pinned` — the
  worker needs nothing installed, and the agent, CI and the image build with one version;
- `USE_CASES.md` as play scenarios, `CLAUDE.md` with the conventions.

No setting says a project is a game: `games.is_game` looks for `project.godot` in the agent's checkout, so a
Godot repository connected by hand counts too. For a game the PM, the developer, the reviewer, the PM on stage
and the scout get the game rules next to the owner's notes (`prompts.GAME` and the agent's part of
`prompts.GAME_ROLES`): the PM's brief is a short game design note (core loop, one-finger controls, win and lose,
balance numbers); the developer plays the Web build before finishing; the PM on stage checks that it runs and
plays and leaves fun to the owner; and while `USE_CASES.md` says the game is a prototype (the template's first
line, changed by a task when the owner likes the game) nobody adds or asks for polish.

Stage QA (`worker/qa.py`) knows a game by its page (Godot's loader and a canvas) and checks it as one: the
engine has to start within a minute (the page's own notice says why if it can't), script errors in the console
are problems, and the game is opened once more with `?autoplay` and filmed for four frames, 2.5 s apart. Frames
that are all the same mean the game stands still: a problem like any other, so it becomes a fix task. The frames
are the task's screenshots, the middle one goes into the owner's message (`QAResult.picture`).

The template lives only on stage until the first release, so prod appears then, as for any project. Stage gets the
template's image right away (a jumping square) and shows it until the prototype lands. Nothing is automated
towards the app stores: the owner exports for Android and iOS by hand, so the repository stays a plain Godot
project.

## Chats

A chat is a conversation with an agent about a *subject* (`autodev/chats.py`).

- **A task**: «Чат» on the task page lists its chats, a chat per question («Новый чат»; ❔ next
  to a test-plan step starts one quoting the step). A chat with a proposal the owner hasn't answered
  is listed in «Ждут вас» on the home screen.
- **A project**: for thinking something through before there is a task. «Сначала обсудить» in the new-task
  sheet starts a chat with what the owner typed there (empty: the list of earlier ones), «Чат» on
  the project page lists them. The agent explains how things work now and recommends an approach;
  when the owner settles on one it proposes `new_task`, whose description carries what was decided.

The «Чаты» page (`/chats`) is the single way in: all chats of all projects, task ones included, newest
first with a project filter, and a box that starts a new one about the chosen project.

A finished chat stays in the list with what it came to («доработать → #N»), and a new one starts
without its conversation: what earlier chats decided reaches it through the subject's context (a
task's follow-ups, the project's tasks, and every approved or rejected proposal).

- The API stores the owner's message and marks the chat `queued`. A chat slot in the worker
  (`AUTODEV_CHAT_SLOTS`, default 2; not paused with the developers) claims it and runs one Claude turn.
- The agent is read-only: a checkout of the project's stage branch at `$AUTODEV_WORKDIR/chats/<chat id>`,
  refreshed before every turn (removed after 3 idle days), no Edit/Write tools. It reads code,
  `gh pr diff`, the stage site.
- One Claude session per chat (`--resume`). The subject's context (task, its plan with ticks,
  follow-ups, QA, project) goes in the first turn, and again whenever it changed. If the session is
  gone, a fresh one gets the context plus the conversation so far.
- Messages written while the agent answers are answered in the next turn. «Стоп» stops the turn.
- The agent never changes anything itself: it returns `{reply, proposals}`. A proposal (a follow-up to
  the task, a new task) waits in its message until the owner taps approve; then the API applies it
  and adds an event message the agent sees next turn.
- To chat about something else, add a `Subject` with its `topic()` and
  actions to `SUBJECTS`; the API, the chat slots and the dashboard's `<ChatSheet>` work as they are.

## Dashboard

`dashboard/` is a phone-first Next.js app: three tabs (tasks, chats, projects), «＋ Задача» on every
screen and the settings behind the header's gear. Every screen polls the API (`lib/hooks.ts`); the shell
(`components/Shell.tsx`) holds what they share — the projects, the project the lists are narrowed to,
the new-task sheet.

- **One reading of a status** (`lib/standing.ts`): whose move a task is — the owner's, the agents',
  nobody's — and what to call it. Cards, the task header and the home lists all take it from there, so
  a task is named the same everywhere.
- **Home** (`app/page.tsx`, `lib/feed.ts`): three lists by whose move it is — «Ждут вас», «В работе»,
  «Готово» — with follow-ups stacked into their main task's card (`lib/stack.ts`). «Ждут вас» also holds
  the projects whose stage is checked and can go to prod and the chats where the agent proposed
  something (`GET /api/chats/?pending=true`); its size is the number on the nav. A scout's proposal is
  decided right in the list. Cancelled tasks and rejected proposals fold away under «Готово».
- **Task page** (`app/tasks/[id]/page.tsx`, `components/task/`): what the owner came for goes first —
  the agent's steps while it works or after it failed, the PM's verdict and the test plan once the
  change landed, the request before anyone started; a line under the status says what happens next.
  The row of buttons holds the step the task waits for; the rarer ones (its PRs, the PM switch, a plan
  rebuild, deletion) are under «Ещё». While a change waits for the owner's check, the two verdicts —
  «Проверено» and «Доработать» — stay at the bottom of the screen (`components/task/Verdict.tsx`), and
  so does taking «Проверено» back.
- **Project page** (`app/projects/[id]/page.tsx`): its tasks (the home screen narrowed to it) and the
  pause, the release (quiet until everything on stage is checked), the scout with its mode switch, the
  autopilot (`components/AutopilotCard.tsx`), its versions with «Открыть». What a project is set up with —
  the form and its secrets — is a page of its own (`…/settings`).

## Subscription limits

Claude reports a rejected rate limit (`rate_limit_event`), or the result text says the limit was hit.
In that case the task goes back to `queued` and every slot pauses until the reset time
(`WorkerContext.pause`; the dashboard's header shows it).
