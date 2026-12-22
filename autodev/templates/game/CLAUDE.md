# A mobile game on Godot 4

Portrait, played with one finger. Stage and prod serve its Web export, opened in a phone browser.
The owner exports it for Android and iOS by hand from the Godot editor, so the repository stays a
plain Godot project that exports anywhere: no Web-only code outside `scripts/autoplay.gd`.

## Commands

```bash
./run_tests.sh                                                   # the tests in tests/, no window
./godot.sh --headless --quit-after 600 -- --autoplay             # 600 frames of the game playing itself: script errors show here
./godot.sh --headless --export-release Web build/web/index.html  # the Web build
python3 -m http.server -d build/web 8060                         # then http://localhost:8060/?autoplay in a phone-sized browser
docker build .                                                   # what CI runs on a merge request: tests, then the export
```

`./godot.sh` is the Godot pinned in `.godot-version` (the first call downloads it); never call another one.

## Structure

- `project.godot` — 720×1280 portrait, stretched to any phone (`canvas_items`, `expand`): place things
  by `get_viewport_rect()`, not by fixed screen coordinates. Web export preset: `export_presets.cfg`,
  threads off — that is what lets it run in mobile Safari; leave it so.
- `balance.json` — every number that shapes how the game feels (speeds, gaps, timings, scores).
  Scripts read them with `Balance.num("key")`; none is written into a script.
- `scripts/game.gd` — the rules, without drawing or input. `scripts/main.gd` — draws them and passes taps.
  Keep the split: the tests play the rules directly, and so does the autoplay.
- `scripts/autoplay.gd` — the `?autoplay` switch (below).
- `tests/` — GUT tests (`extends GutTest`); Godot itself ignores the folder (`.gdignore`), so it never
  gets into an export. GUT is fetched by `run_tests.sh` into `addons/gut`, not committed.
- `Dockerfile`, `deploy/` — the image the platform runs. `.gitlab-ci.yml` takes the shared CI
  template, whose `build-image` job builds the image; don't override it.
- `USE_CASES.md` — the play scenarios and the stage the game is at (prototype or beyond).

## Conventions

- **One finger.** Input is `InputEventScreenTouch` (a mouse click arrives as one too): the same code
  works in a browser, on Android and on iOS.
- **Prototype look.** Shapes drawn in code (`_draw`, `ColorRect`, `Polygon2D`), flat colours, the default
  font. A CC0 asset only where a shape won't do: into `assets/`, its source into `assets/CREDITS.md`.
- **Autoplay.** With `Autoplay.enabled` the game starts by itself, plays through the same methods a tap
  calls, loses and starts again, on and on. QA and screenshots rely on it: keep it working with every
  change, and make it play well enough to show the whole loop.
- **Saved data** (a best score) goes to `user://`: it works in a browser and on a phone alike.
- **Tests** cover the rules: what a tap does, how a run is lost, how the score counts.
- **Deploy contract**: the container listens on `PORT`, `GET /healthz` answers 200, `GET /version`
  returns `{"sha": "<GIT_SHA>"}` — all in `deploy/nginx.conf.template`. Platform settings: `deploy/values.yaml`.
