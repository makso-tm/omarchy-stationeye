"""When to refresh which camera still while the panel is open (#60).

Surveillance Station sends stills at full resolution, often about 0.8 MB at 4K, so with
many cameras a refresh every few seconds costs tens of Mbit/s. Only the stills the panel
shows are refreshed. Cameras with motion follow the user's interval; the others get a
longer one when needed to keep the traffic under BUDGET. Plain functions, so the
schedule can be tested without a NAS or threads.
"""

from __future__ import annotations

BUDGET = 20_000_000 / 8     # bytes per second: about 20 Mbit/s of stills
EARLY = 0.05                # seconds: a still due this soon counts as due now
MIN_WAIT = 0.2              # seconds: shortest pause between rounds


def interval(minimum: float, count: int, still_bytes: float) -> float:
    """Seconds between refreshes of a still: the user's interval, or longer when `count`
    stills of `still_bytes` each would exceed the budget. Unknown size: the user's."""
    if count <= 0 or still_bytes <= 0:
        return minimum
    return max(minimum, count * still_bytes / BUDGET)


def period(camera_id: str, active: set[str], minimum: float, longer: float) -> float:
    return minimum if camera_id in active else longer


def due(targets: list[str], active: set[str], last: dict[str, float], now: float,
        minimum: float, longer: float) -> list[str]:
    """The stills to fetch now, cameras with motion first, otherwise in panel order.
    A still never fetched is due."""
    ready = [c for c in targets
             if c not in last or now - last[c] >= period(c, active, minimum, longer) - EARLY]
    return [c for c in ready if c in active] + [c for c in ready if c not in active]


def wait(targets: list[str], active: set[str], last: dict[str, float], now: float,
         minimum: float, longer: float) -> float | None:
    """Seconds until the next still is due; None when the panel shows none."""
    if not targets:
        return None
    soonest = min(last.get(c, now) + period(c, active, minimum, longer) for c in targets)
    return max(MIN_WAIT, soonest - now)
