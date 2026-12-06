"""Pure rules for the two-press factory reset window and request lifetime.

A factory reset takes two long presses within WINDOW seconds, counted from
when the confirm screen finishes drawing. Both files stamp the kernel's
boot_id and a monotonic time rather than the wall clock: NTP steps the wall
clock after boot, and a different boot_id makes a file left behind by a
power-off invalid.
"""
from dataclasses import dataclass

WINDOW = 15       # seconds shown on the confirm screen
START_SLACK = 5   # extra seconds to absorb systemd + Python startup on a Pi Zero
REQUEST_TTL = 60  # seconds a reset request stays valid for the root service


@dataclass(frozen=True)
class Arm:
    boot_id: str
    expires: float
    token: str


@dataclass(frozen=True)
class Request:
    boot_id: str
    at: float


def is_armed(arm: Arm | None, boot_id: str, now: float) -> bool:
    """True while an arm from this boot is still within WINDOW + START_SLACK.

    `arm.expires` is `now + WINDOW` when armed, so the expiry unit wakes at
    the advertised 15 s; the confirm check keeps accepting until
    `expires + START_SLACK`. The upper bound rejects a corrupted or
    hand-written far-future expiry.
    """
    if arm is None or not boot_id or arm.boot_id != boot_id:
        return False
    remaining = (arm.expires + START_SLACK) - now
    return 0 <= remaining <= WINDOW + START_SLACK


def request_valid(req: Request | None, boot_id: str, now: float) -> bool:
    """True when a reset request came from this boot within REQUEST_TTL."""
    if req is None or not boot_id or req.boot_id != boot_id:
        return False
    age = now - req.at
    return 0 <= age <= REQUEST_TTL
