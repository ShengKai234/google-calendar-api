"""Tests for SystemdActivity unit classification (refresh, button, setup)."""
import pytest

from gcal_epd.infrastructure.power.activity import (
    BUTTON_UNITS,
    REFRESH_UNITS,
    SETUP_UNITS,
    UPDATE_UNIT,
    SystemdActivity,
)
from gcal_epd.infrastructure.power.system import UnitState


class FakeSystem:
    def __init__(self, busy_unit: str = ""):
        self.busy_unit = busy_unit

    def unit_state(self, unit: str) -> UnitState:
        if unit == self.busy_unit:
            return UnitState("activating", None)
        return UnitState("inactive", None)

    def remote_sessions(self) -> int:
        return 0

    def command_lines(self) -> list[list[str]]:
        return []


def test_factory_reset_units_are_classified():
    assert "epd-button@reset.service" in BUTTON_UNITS
    assert "epd-button@reset.service" in REFRESH_UNITS
    assert "epd-reset-expire.service" in REFRESH_UNITS
    assert "epd-factory-reset.service" in SETUP_UNITS


@pytest.mark.parametrize("unit", [
    "epd-button@reset.service",
    "epd-reset-expire.service",
])
def test_reset_refresh_units_report_refreshing(unit):
    act = SystemdActivity(FakeSystem(busy_unit=unit), monotonic=lambda: 100.0).activity()
    assert act.refreshing == unit
    assert act.setup == ""
    assert act.last_refresh_end == 100.0


def test_factory_reset_unit_reports_setup():
    unit = "epd-factory-reset.service"
    act = SystemdActivity(FakeSystem(busy_unit=unit), monotonic=lambda: 100.0).activity()
    assert act.setup == unit
    assert act.refreshing == ""


def test_all_known_units_idle_reports_no_activity():
    assert UPDATE_UNIT == "epd-update.service"
    act = SystemdActivity(FakeSystem(), monotonic=lambda: 100.0).activity()
    assert act.setup == ""
    assert act.refreshing == ""
    assert act.updating == ""
    assert act.queued == ""
