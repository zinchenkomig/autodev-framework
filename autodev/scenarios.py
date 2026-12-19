"""The owner's main scenarios: ``USE_CASES.md`` at the root of a project's repository.

The owner writes there what the product is for: its few main scenarios, step by step, the data
they have to work on and their acceptance criteria. Every agent gets the file in its prompt, so
they all measure a change by the same scenarios the owner does; the scout walks each of them end
to end on stage. It lives in the repository, not in the project's settings, so a change to it is
reviewed and versioned like the code it describes.

What the scout saw is the project's storyboard (``Project.storyboard``): each scenario with its
verdict and a screenshot of every step (``ScenarioShot``), replaced by every run that walked them.
The owner gets it once after each release, to see the product the way the agents do:
``{"at", "release", "scenarios": [{"name", "verdict", "note", "steps": [{"caption", "shot"}]}]}``.
"""

from __future__ import annotations

from pathlib import Path

FILE = "USE_CASES.md"
#: Read on every run of every agent: a file longer than this is cut, the agents can open the rest.
LIMIT = 12_000


def read(checkout: str | Path) -> str | None:
    """The scenarios in *checkout*, or None when the project has none."""
    try:
        text = (Path(checkout) / FILE).read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return None
    if len(text) > LIMIT:
        text = text[:LIMIT].rstrip() + f"\n\n… (cut here; the whole file is {FILE} in the repository)"
    return text or None


#: The verdict of a walked scenario: every acceptance criterion holds on screen, or some don't.
VERDICTS = ("ok", "gaps")
#: A storyboard is looked through on a phone: a few steps per scenario, a few scenarios.
MAX_STEPS = 8
MAX_SCENARIOS = 6


def walked(raw) -> list[dict]:
    """The scenarios the scout walked, as the storyboard keeps them:
    ``{"name", "verdict", "note", "steps": [{"caption", "screenshot"}]}`` (the file name, swapped for a shot id
    once the shot is saved). What isn't one is dropped."""
    out = []
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict) or not str(item.get("name") or "").strip():
            continue
        steps = [
            {"caption": str(step.get("caption") or "").strip()[:300], "screenshot": str(step.get("screenshot") or "")}
            for step in (item.get("steps") if isinstance(item.get("steps"), list) else [])
            if isinstance(step, dict)
        ]
        out.append(
            {
                "name": str(item["name"]).strip()[:200],
                "verdict": item.get("verdict") if item.get("verdict") in VERDICTS else "gaps",
                "note": str(item.get("note") or "").strip()[:1000],
                "steps": steps[:MAX_STEPS],
            }
        )
    return out[:MAX_SCENARIOS]
