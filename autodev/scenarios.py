"""The owner's main scenarios: ``USE_CASES.md`` at the root of a project's repository.

The owner writes there what the product is for: its few main scenarios, step by step, the data
they have to work on and their acceptance criteria. Every agent gets the file in its prompt, so
they all measure a change by the same scenarios the owner does; the scout walks each of them end
to end on stage. It lives in the repository, not in the project's settings, so a change to it is
reviewed and versioned like the code it describes.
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
