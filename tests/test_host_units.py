"""Host systemd units shipped by autodev-update.sh."""

from configparser import ConfigParser
from pathlib import Path

UNITS = Path(__file__).resolve().parent.parent / "deploy" / "host"


def _service(name: str) -> dict[str, str]:
    parser = ConfigParser(strict=False, interpolation=None)
    parser.optionxform = str  # type: ignore[assignment,method-assign]
    parser.read(UNITS / name)
    return dict(parser["Service"])


def _bytes(value: str) -> int:
    units = {"K": 1 << 10, "M": 1 << 20, "G": 1 << 30}
    return int(value[:-1]) * units[value[-1]] if value[-1] in units else int(value)


def test_worker_memory_is_bounded() -> None:
    """Agents' builds and browsers must not be able to starve the shared host (k3s, stages, CI).

    A memory-hungry session should be OOM-killed inside the worker's cgroup, not freeze the
    machine, and that kill must not take the worker and its other sessions down with it.
    """
    service = _service("autodev-worker.service")
    assert "MemoryMax" in service and "MemoryHigh" in service
    high, cap = _bytes(service["MemoryHigh"]), _bytes(service["MemoryMax"])
    assert high < cap <= 8 << 30  # well under the 16 GB host
    assert service.get("OOMPolicy") == "continue"
