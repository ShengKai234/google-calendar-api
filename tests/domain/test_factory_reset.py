"""Pure rules for the two-press factory reset window and request lifetime."""
import math

import pytest

from gcal_epd.domain.factory_reset import (
    REQUEST_TTL,
    START_SLACK,
    WINDOW,
    Arm,
    Request,
    is_armed,
    request_valid,
)

BOOT = "11111111-2222-3333-4444-555555555555"
OTHER_BOOT = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"


def test_constants():
    assert WINDOW == 15
    assert START_SLACK == 5
    assert REQUEST_TTL == 60


def test_is_armed_inside_window():
    arm = Arm(boot_id=BOOT, expires=100.0 + WINDOW, token="tok-1")
    assert is_armed(arm, BOOT, 100.0)
    assert is_armed(arm, BOOT, 107.5)
    assert is_armed(arm, BOOT, 100.0 + WINDOW)


def test_is_armed_accepts_up_to_slack_edge():
    """Confirm accepts until expires + START_SLACK for systemd + Python startup."""
    arm = Arm(boot_id=BOOT, expires=100.0 + WINDOW, token="tok-1")
    assert is_armed(arm, BOOT, 100.0 + WINDOW + 2.5)
    assert is_armed(arm, BOOT, 100.0 + WINDOW + START_SLACK)


def test_is_armed_rejects_past_slack():
    arm = Arm(boot_id=BOOT, expires=100.0 + WINDOW, token="tok-1")
    assert not is_armed(arm, BOOT, 100.0 + WINDOW + START_SLACK + 0.01)
    assert not is_armed(arm, BOOT, 500.0)


def test_is_armed_rejects_other_boot_and_empty_boot():
    arm = Arm(boot_id=BOOT, expires=100.0 + WINDOW, token="tok-1")
    assert not is_armed(arm, OTHER_BOOT, 105.0)
    assert not is_armed(arm, "", 105.0)
    assert not is_armed(Arm(boot_id="", expires=100.0 + WINDOW, token="tok-1"), "", 105.0)


def test_is_armed_rejects_far_future_expiry():
    """A corrupted or hand-written far-future expiry must never arm a reset."""
    arm = Arm(boot_id=BOOT, expires=100.0 + WINDOW + 1.0, token="tok-1")
    assert not is_armed(arm, BOOT, 100.0)
    far = Arm(boot_id=BOOT, expires=10_000.0, token="tok-1")
    assert not is_armed(far, BOOT, 100.0)


def test_is_armed_none_and_non_finite():
    assert not is_armed(None, BOOT, 100.0)
    assert not is_armed(Arm(BOOT, math.nan, "tok-1"), BOOT, 100.0)
    assert not is_armed(Arm(BOOT, math.inf, "tok-1"), BOOT, 100.0)
    assert not is_armed(Arm(BOOT, -math.inf, "tok-1"), BOOT, 100.0)


def test_request_valid_fresh_and_edge():
    req = Request(boot_id=BOOT, at=200.0)
    assert request_valid(req, BOOT, 200.0)
    assert request_valid(req, BOOT, 230.0)
    assert request_valid(req, BOOT, 200.0 + REQUEST_TTL)


def test_request_valid_rejects_stale():
    req = Request(boot_id=BOOT, at=200.0)
    assert not request_valid(req, BOOT, 200.0 + REQUEST_TTL + 0.01)
    assert not request_valid(req, BOOT, 1000.0)


def test_request_valid_rejects_other_boot_and_empty_boot():
    req = Request(boot_id=BOOT, at=200.0)
    assert not request_valid(req, OTHER_BOOT, 205.0)
    assert not request_valid(req, "", 205.0)
    assert not request_valid(Request(boot_id="", at=200.0), "", 205.0)


def test_request_valid_rejects_negative_age_and_none():
    req = Request(boot_id=BOOT, at=200.0)
    assert not request_valid(req, BOOT, 199.9)
    assert not request_valid(None, BOOT, 200.0)
    assert not request_valid(Request(BOOT, math.nan), BOOT, 200.0)
    assert not request_valid(Request(BOOT, math.inf), BOOT, 200.0)


def test_dataclasses_are_frozen():
    arm = Arm(boot_id=BOOT, expires=115.0, token="tok-1")
    req = Request(boot_id=BOOT, at=100.0)
    with pytest.raises(AttributeError):
        arm.token = "other"  # type: ignore[misc]
    with pytest.raises(AttributeError):
        req.at = 0.0  # type: ignore[misc]
