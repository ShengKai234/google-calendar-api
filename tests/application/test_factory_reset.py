"""Tests for the root factory-reset entry point — all side effects are faked."""
import os
import signal
import subprocess
from contextlib import contextmanager

import pytest

from gcal_epd import factory_reset
from gcal_epd.domain.factory_reset import REQUEST_TTL, Arm, Request
from gcal_epd.infrastructure.factory_reset_files import (
    ARM_FILE,
    REQUEST_FILE,
    write_arm,
    write_request,
)

BOOT = "11111111-2222-3333-4444-555555555555"
OTHER_BOOT = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"


class FakeNM:
    def __init__(self, events, result=(2, 0)):
        self.events = events
        self.result = result
        self.calls = 0

    def delete_wifi_connections(self):
        self.calls += 1
        self.events.append("wifi")
        return self.result


class FakeRun:
    def __init__(self, events, rc=0):
        self.events = events
        self.rc = rc
        self.calls = []

    def __call__(self, cmd, **kwargs):
        self.calls.append(list(cmd))
        self.events.append(("run", list(cmd)))
        return subprocess.CompletedProcess(cmd, self.rc, "", "")


def _seed_data(data):
    (data / "ics_feeds.toml").write_text('[[feed]]\nurl = "https://example.com/a.ics"\n')
    (data / "ics_feeds.pending.toml").write_text('[[feed]]\nurl = "https://example.com/p.ics"\n')
    (data / "power_schedule.toml").write_text('enabled = true\nslots = ["07:00"]\n')
    (data / "display_mode.toml").write_text('mode = "privacy"\n')
    (data / "preview.png").write_bytes(b"png")
    write_arm(data / ARM_FILE, Arm(boot_id=BOOT, expires=115.0, token="tok-1"))
    # Files that must NOT be reset
    (data / "update-state.json").write_text('{"version": "0.6.0"}')
    (data / "panel.lock").write_text("")


def test_no_request_does_nothing(tmp_path):
    _seed_data(tmp_path)
    events = []
    nm = FakeNM(events)
    runner = FakeRun(events)

    rc = factory_reset.main(
        [],
        nm=nm,
        run=runner,
        draw=lambda: events.append("draw"),
        clock=lambda: 100.0,
        boot_id=BOOT,
        data=tmp_path,
    )
    assert rc == 0
    assert events == []
    assert (tmp_path / "ics_feeds.toml").exists()
    assert (tmp_path / "display_mode.toml").exists()


@pytest.mark.parametrize("setup", [
    lambda p: write_request(p, Request(boot_id=OTHER_BOOT, at=95.0)),
    lambda p: write_request(p, Request(boot_id=BOOT, at=100.0 - REQUEST_TTL - 1.0)),
    lambda p: write_request(p, Request(boot_id=BOOT, at=105.0)),
    lambda p: p.write_text("not valid toml [[["),
], ids=["other_boot", "stale", "negative_age", "malformed"])
def test_invalid_request_is_cleared_and_nothing_else_runs(tmp_path, setup):
    _seed_data(tmp_path)
    req_path = tmp_path / REQUEST_FILE
    setup(req_path)
    assert req_path.exists()

    events = []
    nm = FakeNM(events)
    runner = FakeRun(events)

    rc = factory_reset.main(
        [],
        nm=nm,
        run=runner,
        draw=lambda: events.append("draw"),
        clock=lambda: 100.0,
        boot_id=BOOT,
        data=tmp_path,
    )
    assert rc == 0
    assert not req_path.exists()
    assert events == []
    assert (tmp_path / "ics_feeds.toml").exists()
    assert (tmp_path / "display_mode.toml").exists()


def test_valid_request_runs_in_exact_order(tmp_path, monkeypatch):
    """Order: clear request first, draw, delete targets, delete Wi-Fi, reboot."""
    _seed_data(tmp_path)
    req_path = tmp_path / REQUEST_FILE
    write_request(req_path, Request(boot_id=BOOT, at=95.0))

    events = []
    real_delete = factory_reset.delete_targets

    def tracked_delete(paths, data):
        assert not req_path.exists(), "request must be cleared before deleting targets"
        events.append("delete")
        return real_delete(paths, data)

    def tracked_draw():
        assert not req_path.exists(), "request must be cleared before drawing"
        assert (tmp_path / "ics_feeds.toml").exists(), "draw must run before deleting targets"
        events.append("draw")

    monkeypatch.setattr(factory_reset, "delete_targets", tracked_delete)
    nm = FakeNM(events)
    runner = FakeRun(events)

    rc = factory_reset.main(
        [],
        nm=nm,
        run=runner,
        draw=tracked_draw,
        clock=lambda: 100.0,
        boot_id=BOOT,
        data=tmp_path,
    )
    assert rc == 0
    assert events == ["draw", "delete", "wifi", ("run", ["systemctl", "reboot"])]
    assert not req_path.exists()
    for name in (
        "ics_feeds.toml",
        "ics_feeds.pending.toml",
        "power_schedule.toml",
        "display_mode.toml",
        "preview.png",
        ARM_FILE,
    ):
        assert not (tmp_path / name).exists()
    assert (tmp_path / "update-state.json").exists()
    assert (tmp_path / "panel.lock").exists()


def test_draw_exception_is_logged_and_reset_continues(tmp_path, caplog):
    _seed_data(tmp_path)
    write_request(tmp_path / REQUEST_FILE, Request(boot_id=BOOT, at=95.0))
    events = []

    def broken_draw():
        events.append("draw-failed")
        raise RuntimeError("panel missing")

    nm = FakeNM(events)
    runner = FakeRun(events)

    rc = factory_reset.main(
        [],
        nm=nm,
        run=runner,
        draw=broken_draw,
        clock=lambda: 100.0,
        boot_id=BOOT,
        data=tmp_path,
    )
    assert rc == 0
    assert events == ["draw-failed", "wifi", ("run", ["systemctl", "reboot"])]
    assert not (tmp_path / "ics_feeds.toml").exists()
    assert "panel missing" in caplog.text


def test_targets_computed_before_config_local_deleted(tmp_path):
    """Custom feeds_file/schedule_file/output_path in config.local.toml are deleted too."""
    (tmp_path / "config.local.toml").write_text(
        '[[sources]]\n'
        'type = "ics"\n'
        'feeds_file = "private_feeds.toml"\n'
        '\n'
        '[power]\n'
        'schedule_file = "my_schedule.toml"\n'
        '\n'
        '[display]\n'
        'output_path = "my_preview.png"\n',
        encoding="utf-8",
    )
    for name in (
        "private_feeds.toml",
        "private_feeds.pending.toml",
        "my_schedule.toml",
        "my_preview.png",
    ):
        (tmp_path / name).write_text("data")
    write_request(tmp_path / REQUEST_FILE, Request(boot_id=BOOT, at=95.0))

    events = []
    rc = factory_reset.main(
        [],
        nm=FakeNM(events),
        run=FakeRun(events),
        draw=lambda: events.append("draw"),
        clock=lambda: 100.0,
        boot_id=BOOT,
        data=tmp_path,
    )
    assert rc == 0
    for name in (
        "config.local.toml",
        "private_feeds.toml",
        "private_feeds.pending.toml",
        "my_schedule.toml",
        "my_preview.png",
    ):
        assert not (tmp_path / name).exists()


def test_corrupt_config_local_still_resets_defaults_and_deletes_itself(tmp_path, caplog):
    _seed_data(tmp_path)
    (tmp_path / "config.local.toml").write_text("broken toml [[[")
    write_request(tmp_path / REQUEST_FILE, Request(boot_id=BOOT, at=95.0))

    events = []
    rc = factory_reset.main(
        [],
        nm=FakeNM(events),
        run=FakeRun(events),
        draw=lambda: events.append("draw"),
        clock=lambda: 100.0,
        boot_id=BOOT,
        data=tmp_path,
    )
    assert rc == 0
    assert not (tmp_path / "config.local.toml").exists()
    assert not (tmp_path / "ics_feeds.toml").exists()
    assert events == ["draw", "wifi", ("run", ["systemctl", "reboot"])]
    assert caplog.text


def test_dry_run_touches_nothing_and_does_not_reboot(tmp_path, caplog):
    _seed_data(tmp_path)
    req_path = tmp_path / REQUEST_FILE
    write_request(req_path, Request(boot_id=BOOT, at=95.0))
    events = []

    with caplog.at_level("INFO"):
        rc = factory_reset.main(
            ["--dry-run"],
            nm=FakeNM(events),
            run=FakeRun(events),
            draw=lambda: events.append("draw"),
            clock=lambda: 100.0,
            boot_id=BOOT,
            data=tmp_path,
        )
    assert rc == 0
    assert events == []
    assert req_path.exists()
    assert (tmp_path / "ics_feeds.toml").exists()
    assert (tmp_path / "display_mode.toml").exists()
    assert "dry-run" in caplog.text.lower()


@pytest.mark.parametrize("non_empty", [False, True], ids=["empty_dir", "non_empty_dir"])
def test_directory_at_request_path_is_removed_and_returns_zero(tmp_path, non_empty):
    _seed_data(tmp_path)
    req_dir = tmp_path / REQUEST_FILE
    req_dir.mkdir()
    if non_empty:
        (req_dir / "nested.txt").write_text("junk")

    events = []
    rc = factory_reset.main(
        [],
        nm=FakeNM(events),
        run=FakeRun(events),
        draw=lambda: events.append("draw"),
        clock=lambda: 100.0,
        boot_id=BOOT,
        data=tmp_path,
    )
    assert rc == 0
    assert not req_dir.exists()
    assert events == []
    assert (tmp_path / "ics_feeds.toml").exists()


@contextmanager
def _no_hang(seconds: int = 1):
    def _alarm(signum, frame):
        raise AssertionError(f"blocked for > {seconds}s")

    prev = signal.signal(signal.SIGALRM, _alarm)
    signal.alarm(seconds)
    try:
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, prev)


def test_fifo_at_request_path_is_removed_and_returns_zero(tmp_path):
    _seed_data(tmp_path)
    req_fifo = tmp_path / REQUEST_FILE
    os.mkfifo(req_fifo)

    events = []
    with _no_hang():
        rc = factory_reset.main(
            [],
            nm=FakeNM(events),
            run=FakeRun(events),
            draw=lambda: events.append("draw"),
            clock=lambda: 100.0,
            boot_id=BOOT,
            data=tmp_path,
        )
    assert rc == 0
    assert not req_fifo.exists()
    assert events == []
    assert (tmp_path / "ics_feeds.toml").exists()


def test_dry_run_help_mentions_request_not_consumed(capsys):
    with pytest.raises(SystemExit) as exc:
        factory_reset.main(["--help"])
    assert exc.value.code == 0
    out = capsys.readouterr().out.lower()
    assert "request" in out and "consum" in out

