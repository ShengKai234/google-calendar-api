"""The PiSugar's custom button: what each press does."""
import os
import secrets
import signal
from contextlib import contextmanager
from pathlib import Path

import pytest

from gcal_epd import buttons
from gcal_epd.domain.factory_reset import (
    START_SLACK,
    WINDOW,
    Arm,
    Request,
    is_armed,
)
from gcal_epd.infrastructure.display_mode_file import MODE_FILE
from gcal_epd.infrastructure.factory_reset_files import (
    ARM_FILE,
    REQUEST_FILE,
    read_arm,
    read_request,
    write_arm,
)

BOOT = "11111111-2222-3333-4444-555555555555"
OTHER_BOOT = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"


def test_gestures_include_long_reset():
    assert buttons.GESTURES == {
        "single": "privacy",
        "double": "refresh",
        "long": "reset",
    }


def test_pisugar_server_only_starts_a_unit():
    """pisugar-server runs this as root through /bin/sh, and joins its words
    with single spaces: one plain command, no quoting, no app code."""
    cmd = buttons.command("refresh")
    assert cmd == "systemctl start --no-block epd-button@refresh.service"
    assert not set(cmd) & set("'\"$`;&|<>\\")
    assert "epd-button@reset.service" in buttons.command("reset")


def test_commands_cover_every_gesture():
    assert buttons.commands() == {
        "single": "systemctl start --no-block epd-button@privacy.service",
        "double": "systemctl start --no-block epd-button@refresh.service",
        "long": "systemctl start --no-block epd-button@reset.service",
    }


def test_actions_include_reset_and_expire():
    assert set(buttons.ACTIONS) >= {"privacy", "refresh", "reset", "expire"}


def test_refresh_redraws_like_the_timer(monkeypatch):
    calls = []
    monkeypatch.setattr("gcal_epd.main.main", lambda argv=None: calls.append(argv))
    assert buttons.main(["refresh"]) == 0
    assert calls == [["--display", "--no-setup"]]


def test_an_unknown_action_is_refused(monkeypatch):
    monkeypatch.setattr("gcal_epd.main.main", lambda argv=None: pytest.fail("ran"))
    with pytest.raises(SystemExit) as e:
        buttons.main(["bogus"])
    assert e.value.code == 2


def test_privacy_switches_the_page_then_redraws(monkeypatch, tmp_path):
    from gcal_epd.infrastructure import display_mode_file as dm
    path = tmp_path / dm.MODE_FILE
    monkeypatch.setattr(buttons, "mode_file", lambda: path)
    monkeypatch.setattr(buttons, "_data_dir", lambda: tmp_path)
    seen = []
    monkeypatch.setattr("gcal_epd.main.main",
                        lambda argv=None: seen.append((dm.load_mode(path), argv)))
    assert buttons.main(["privacy"]) == 0
    assert buttons.main(["privacy"]) == 0
    assert seen == [(dm.PRIVACY, ["--display", "--no-setup"]),
                    (dm.CALENDAR, ["--display", "--no-setup"])]


def test_the_switch_waits_for_a_drawing_in_progress(monkeypatch, tmp_path):
    """Review 56-1: a refresh looks at the mode and draws in one hold of
    the panel lock; the switch takes the same lock, so it never lands
    between that look and the push. The redraw comes after, unlocked."""
    from gcal_epd.infrastructure import display_mode_file as dm
    path = tmp_path / dm.MODE_FILE
    monkeypatch.setattr(buttons, "mode_file", lambda: path)
    monkeypatch.setattr(buttons, "_data_dir", lambda: tmp_path)
    order = []

    @contextmanager
    def lock(lock_path):
        assert lock_path == tmp_path / buttons.PANEL_LOCK
        order.append("lock")
        yield
        order.append("unlock")

    monkeypatch.setattr(buttons, "panel_lock", lock)
    monkeypatch.setattr(dm, "toggle", lambda p: order.append("toggle") or dm.PRIVACY)
    monkeypatch.setattr("gcal_epd.main.main", lambda argv=None: order.append("redraw"))
    assert buttons.main(["privacy"]) == 0
    assert order == ["lock", "toggle", "unlock", "redraw"]


# --- factory reset (long press) ----------------------------------------

def _arm(tmp_path, *, expires, token="tok-1", boot_id=BOOT):
    write_arm(tmp_path / ARM_FILE, Arm(boot_id=boot_id, expires=expires, token=token))


@contextmanager
def _tracking_lock(order, tmp_path):
    @contextmanager
    def lock(lock_path, **kwargs):
        assert Path(lock_path) == tmp_path / buttons.PANEL_LOCK
        order.append("lock")
        yield
        order.append("unlock")
    yield lock


def test_first_long_press_arms_after_push_under_the_lock(monkeypatch, tmp_path):
    order = []
    now = [100.0]

    @contextmanager
    def lock(lock_path, **kwargs):
        assert Path(lock_path) == tmp_path / buttons.PANEL_LOCK
        order.append("lock")
        yield
        # Arm must be written before the lock is released (DESIGN §2).
        assert (tmp_path / ARM_FILE).exists()
        order.append("unlock")

    monkeypatch.setattr(buttons, "panel_lock", lock)

    def push(img, offset=(0, 0), lock=None, take_lock=True):
        assert take_lock is False
        assert (tmp_path / ARM_FILE).exists() is False  # arm only after push
        order.append("push")
        now[0] = 130.0  # push took 30 s; expires counts from return

    monkeypatch.setattr(buttons, "_data_dir", lambda: tmp_path)
    monkeypatch.setattr(buttons, "_push_confirm", push)
    monkeypatch.setattr(buttons, "_boot_id", lambda: BOOT)
    monkeypatch.setattr(buttons, "_clock", lambda: now[0])
    monkeypatch.setattr(secrets, "token_hex", lambda n=8: "deadbeefcafebabe"[: 2 * n])

    assert buttons.main(["reset"]) == 0
    assert order == ["lock", "push", "unlock"]
    arm = read_arm(tmp_path / ARM_FILE)
    assert arm is not None
    assert arm.boot_id == BOOT
    assert arm.expires == 130.0 + WINDOW
    assert arm.token == "deadbeefcafebabe"
    assert not (tmp_path / REQUEST_FILE).exists()


def test_push_failure_does_not_arm(monkeypatch, tmp_path):
    monkeypatch.setattr(buttons, "_data_dir", lambda: tmp_path)
    monkeypatch.setattr(buttons, "_boot_id", lambda: BOOT)
    monkeypatch.setattr(buttons, "_clock", lambda: 100.0)

    def boom(*a, **k):
        raise RuntimeError("panel missing")

    monkeypatch.setattr(buttons, "_push_confirm", boom)
    with pytest.raises(RuntimeError, match="panel missing"):
        buttons.reset()
    assert read_arm(tmp_path / ARM_FILE) is None


def test_second_long_press_within_window_writes_request(monkeypatch, tmp_path):
    _arm(tmp_path, expires=100.0 + WINDOW, token="tok-1")
    monkeypatch.setattr(buttons, "_data_dir", lambda: tmp_path)
    monkeypatch.setattr(buttons, "_boot_id", lambda: BOOT)
    monkeypatch.setattr(buttons, "_clock", lambda: 107.0)
    monkeypatch.setattr(buttons, "_push_confirm",
                        lambda *a, **k: pytest.fail("must not redraw to confirm"))

    assert buttons.main(["reset"]) == 0
    assert read_arm(tmp_path / ARM_FILE) is None
    req = read_request(tmp_path / REQUEST_FILE)
    assert req == Request(boot_id=BOOT, at=107.0)


def test_long_press_after_window_re_arms(monkeypatch, tmp_path):
    _arm(tmp_path, expires=100.0 + WINDOW, token="old")
    now = [100.0 + WINDOW + START_SLACK + 1.0]
    pushed = []

    monkeypatch.setattr(buttons, "_data_dir", lambda: tmp_path)
    monkeypatch.setattr(buttons, "_boot_id", lambda: BOOT)
    monkeypatch.setattr(buttons, "_clock", lambda: now[0])
    monkeypatch.setattr(
        buttons, "_push_confirm",
        lambda *a, **k: pushed.append("push") or now.__setitem__(0, now[0] + 1),
    )
    monkeypatch.setattr(secrets, "token_hex", lambda n=8: "newtoken1")

    assert buttons.main(["reset"]) == 0
    assert pushed == ["push"]
    arm = read_arm(tmp_path / ARM_FILE)
    assert arm is not None
    assert arm.token == "newtoken1"
    assert not (tmp_path / REQUEST_FILE).exists()


def test_privacy_while_armed_cancels_without_toggling(monkeypatch, tmp_path):
    from gcal_epd.infrastructure import display_mode_file as dm
    path = tmp_path / dm.MODE_FILE
    dm.save_mode(path, dm.CALENDAR)
    _arm(tmp_path, expires=100.0 + WINDOW, token="tok-1")

    monkeypatch.setattr(buttons, "mode_file", lambda: path)
    monkeypatch.setattr(buttons, "_data_dir", lambda: tmp_path)
    monkeypatch.setattr(buttons, "_boot_id", lambda: BOOT)
    monkeypatch.setattr(buttons, "_clock", lambda: 105.0)
    toggled = []
    monkeypatch.setattr(dm, "toggle", lambda p: toggled.append(p) or dm.PRIVACY)
    redraws = []
    monkeypatch.setattr("gcal_epd.main.main", lambda argv=None: redraws.append(argv))

    assert buttons.main(["privacy"]) == 0
    assert toggled == []
    assert redraws == [["--display", "--no-setup"]]
    assert read_arm(tmp_path / ARM_FILE) is None
    assert dm.load_mode(path) == dm.CALENDAR


def test_refresh_while_armed_cancels_and_redraws(monkeypatch, tmp_path):
    _arm(tmp_path, expires=100.0 + WINDOW, token="tok-1")
    monkeypatch.setattr(buttons, "_data_dir", lambda: tmp_path)
    monkeypatch.setattr(buttons, "_boot_id", lambda: BOOT)
    monkeypatch.setattr(buttons, "_clock", lambda: 105.0)
    redraws = []
    monkeypatch.setattr("gcal_epd.main.main", lambda argv=None: redraws.append(argv))

    assert buttons.main(["refresh"]) == 0
    assert redraws == [["--display", "--no-setup"]]
    assert read_arm(tmp_path / ARM_FILE) is None


def test_privacy_while_confirm_drawing_cancels_after_lock(monkeypatch, tmp_path):
    """A single press queued behind the confirm push waits for the lock,
    sees armed, and cancels instead of toggling (DESIGN §2)."""
    from gcal_epd.infrastructure import display_mode_file as dm
    path = tmp_path / dm.MODE_FILE
    dm.save_mode(path, dm.CALENDAR)
    # Already armed: simulates the press that arrived while reset() held the lock.
    _arm(tmp_path, expires=100.0 + WINDOW, token="tok-1")
    assert is_armed(read_arm(tmp_path / ARM_FILE), BOOT, 105.0)

    monkeypatch.setattr(buttons, "mode_file", lambda: path)
    monkeypatch.setattr(buttons, "_data_dir", lambda: tmp_path)
    monkeypatch.setattr(buttons, "_boot_id", lambda: BOOT)
    monkeypatch.setattr(buttons, "_clock", lambda: 105.0)
    order = []

    @contextmanager
    def lock(lock_path, **kwargs):
        order.append("lock")
        yield
        order.append("unlock")

    monkeypatch.setattr(buttons, "panel_lock", lock)
    monkeypatch.setattr(dm, "toggle", lambda p: order.append("toggle") or dm.PRIVACY)
    monkeypatch.setattr("gcal_epd.main.main",
                        lambda argv=None: order.append("redraw"))

    assert buttons.main(["privacy"]) == 0
    assert order == ["lock", "unlock", "redraw"]
    assert "toggle" not in order
    assert read_arm(tmp_path / ARM_FILE) is None


def test_expire_token_match_clears_and_refreshes(monkeypatch, tmp_path):
    _arm(tmp_path, expires=100.0 + WINDOW, token="tok-1")
    now = [100.0]
    sleeps = []
    redraws = []

    monkeypatch.setattr(buttons, "_data_dir", lambda: tmp_path)
    monkeypatch.setattr(buttons, "_boot_id", lambda: BOOT)
    monkeypatch.setattr(buttons, "_clock", lambda: now[0])
    monkeypatch.setattr(
        buttons, "_sleep",
        lambda s: (sleeps.append(s), now.__setitem__(0, now[0] + s)),
    )
    monkeypatch.setattr("gcal_epd.main.main", lambda argv=None: redraws.append(argv))

    assert buttons.main(["expire"]) == 0
    assert sleeps  # polled until past expires + START_SLACK
    assert now[0] > 100.0 + WINDOW + START_SLACK
    assert read_arm(tmp_path / ARM_FILE) is None
    assert redraws == [["--display", "--no-setup"]]


def test_expire_token_gone_exits_without_refresh(monkeypatch, tmp_path):
    _arm(tmp_path, expires=100.0 + WINDOW, token="tok-1")
    now = [100.0]
    redraws = []

    def sleep(_s):
        # Confirm press replaced the arm with a new token (or cleared it).
        (tmp_path / ARM_FILE).unlink(missing_ok=True)
        now[0] += 0.5

    monkeypatch.setattr(buttons, "_data_dir", lambda: tmp_path)
    monkeypatch.setattr(buttons, "_boot_id", lambda: BOOT)
    monkeypatch.setattr(buttons, "_clock", lambda: now[0])
    monkeypatch.setattr(buttons, "_sleep", sleep)
    monkeypatch.setattr("gcal_epd.main.main", lambda argv=None: redraws.append(argv))

    assert buttons.main(["expire"]) == 0
    assert redraws == []
    assert read_arm(tmp_path / ARM_FILE) is None


def test_expire_stale_boot_clears_without_refresh(monkeypatch, tmp_path):
    _arm(tmp_path, expires=100.0 + WINDOW, token="tok-1", boot_id=OTHER_BOOT)
    redraws = []
    monkeypatch.setattr(buttons, "_data_dir", lambda: tmp_path)
    monkeypatch.setattr(buttons, "_boot_id", lambda: BOOT)
    monkeypatch.setattr(buttons, "_clock", lambda: 105.0)
    monkeypatch.setattr(buttons, "_sleep", lambda s: pytest.fail("must not poll"))
    monkeypatch.setattr("gcal_epd.main.main", lambda argv=None: redraws.append(argv))

    assert buttons.main(["expire"]) == 0
    assert read_arm(tmp_path / ARM_FILE) is None
    assert redraws == []


def test_expire_newer_token_left_in_place(monkeypatch, tmp_path):
    _arm(tmp_path, expires=100.0 + WINDOW, token="old")
    now = [100.0]
    redraws = []

    def sleep(_s):
        write_arm(tmp_path / ARM_FILE,
                  Arm(boot_id=BOOT, expires=200.0 + WINDOW, token="new"))
        now[0] += 0.5

    monkeypatch.setattr(buttons, "_data_dir", lambda: tmp_path)
    monkeypatch.setattr(buttons, "_boot_id", lambda: BOOT)
    monkeypatch.setattr(buttons, "_clock", lambda: now[0])
    monkeypatch.setattr(buttons, "_sleep", sleep)
    monkeypatch.setattr("gcal_epd.main.main", lambda argv=None: redraws.append(argv))

    assert buttons.main(["expire"]) == 0
    arm = read_arm(tmp_path / ARM_FILE)
    assert arm is not None and arm.token == "new"
    assert redraws == []


def test_expire_malformed_and_directory_arm_are_cleared(monkeypatch, tmp_path):
    monkeypatch.setattr(buttons, "_data_dir", lambda: tmp_path)
    monkeypatch.setattr(buttons, "_boot_id", lambda: BOOT)
    monkeypatch.setattr(buttons, "_clock", lambda: 100.0)
    monkeypatch.setattr(buttons, "_sleep", lambda s: pytest.fail("must not poll"))
    redraws = []
    monkeypatch.setattr("gcal_epd.main.main", lambda argv=None: redraws.append(argv))

    bad = tmp_path / ARM_FILE
    bad.write_text("not valid toml [[[", encoding="utf-8")
    assert buttons.main(["expire"]) == 0
    assert not bad.exists()
    assert redraws == []

    bad.mkdir()
    (bad / "child.txt").write_text("x")
    assert buttons.main(["expire"]) == 0
    assert not bad.exists()
    assert redraws == []


def test_expire_far_future_clears_without_polling(monkeypatch, tmp_path):
    _arm(tmp_path, expires=100.0 + WINDOW + 1000.0, token="tok-1")
    redraws = []
    monkeypatch.setattr(buttons, "_data_dir", lambda: tmp_path)
    monkeypatch.setattr(buttons, "_boot_id", lambda: BOOT)
    monkeypatch.setattr(buttons, "_clock", lambda: 100.0)
    monkeypatch.setattr(buttons, "_sleep", lambda s: pytest.fail("must not poll"))
    monkeypatch.setattr("gcal_epd.main.main", lambda argv=None: redraws.append(argv))

    assert buttons.main(["expire"]) == 0
    assert read_arm(tmp_path / ARM_FILE) is None
    assert redraws == []


def test_expire_sigterm_clears_our_token_in_finally(monkeypatch, tmp_path):
    _arm(tmp_path, expires=100.0 + WINDOW, token="tok-1")
    now = [100.0]
    redraws = []

    def sleep(_s):
        now[0] += 0.5
        os.kill(os.getpid(), signal.SIGTERM)

    monkeypatch.setattr(buttons, "_data_dir", lambda: tmp_path)
    monkeypatch.setattr(buttons, "_boot_id", lambda: BOOT)
    monkeypatch.setattr(buttons, "_clock", lambda: now[0])
    monkeypatch.setattr(buttons, "_sleep", sleep)
    monkeypatch.setattr("gcal_epd.main.main", lambda argv=None: redraws.append(argv))

    with pytest.raises(SystemExit):
        buttons.expire()
    assert read_arm(tmp_path / ARM_FILE) is None
    assert redraws == []


def test_expire_after_window_uses_redraw_not_refresh(monkeypatch, tmp_path):
    _arm(tmp_path, expires=100.0 + WINDOW, token="tok-1")
    now = [100.0]
    redraws = []

    monkeypatch.setattr(buttons, "_data_dir", lambda: tmp_path)
    monkeypatch.setattr(buttons, "_boot_id", lambda: BOOT)
    monkeypatch.setattr(buttons, "_clock", lambda: now[0])
    monkeypatch.setattr(
        buttons, "_sleep",
        lambda s: now.__setitem__(0, now[0] + s),
    )
    monkeypatch.setattr(
        buttons, "refresh",
        lambda: pytest.fail("expire must call _redraw, not refresh"),
    )
    monkeypatch.setattr(buttons, "_redraw", lambda: redraws.append("redraw"))

    assert buttons.main(["expire"]) == 0
    assert redraws == ["redraw"]
    assert read_arm(tmp_path / ARM_FILE) is None


def test_expire_stale_boot_does_not_clear_replaced_arm(monkeypatch, tmp_path):
    _arm(tmp_path, expires=100.0 + WINDOW, token="old", boot_id=OTHER_BOOT)
    redraws = []

    @contextmanager
    def lock(lock_path, **kwargs):
        # A long press on this boot replaced the stale file before we clear.
        write_arm(
            tmp_path / ARM_FILE,
            Arm(boot_id=BOOT, expires=200.0 + WINDOW, token="new"),
        )
        yield

    monkeypatch.setattr(buttons, "panel_lock", lock)
    monkeypatch.setattr(buttons, "_data_dir", lambda: tmp_path)
    monkeypatch.setattr(buttons, "_boot_id", lambda: BOOT)
    monkeypatch.setattr(buttons, "_clock", lambda: 105.0)
    monkeypatch.setattr(buttons, "_sleep", lambda s: pytest.fail("must not poll"))
    monkeypatch.setattr("gcal_epd.main.main", lambda argv=None: redraws.append(argv))

    assert buttons.main(["expire"]) == 0
    arm = read_arm(tmp_path / ARM_FILE)
    assert arm is not None and arm.token == "new"
    assert redraws == []


def test_reset_arms_when_config_local_is_corrupt(monkeypatch, tmp_path):
    (tmp_path / "config.local.toml").write_text("broken toml [[[", encoding="utf-8")
    now = [100.0]
    monkeypatch.setattr(buttons, "_data_dir", lambda: tmp_path)
    monkeypatch.setattr(buttons, "_boot_id", lambda: BOOT)
    monkeypatch.setattr(buttons, "_clock", lambda: now[0])
    monkeypatch.setattr(
        buttons, "_push_confirm",
        lambda *a, **k: now.__setitem__(0, 110.0),
    )
    monkeypatch.setattr(secrets, "token_hex", lambda n=8: "abcd1234" * 2)

    buttons.reset()
    arm = read_arm(tmp_path / ARM_FILE)
    assert arm is not None
    assert arm.expires == 110.0 + WINDOW


def test_mode_file_uses_data_dir(monkeypatch, tmp_path):
    monkeypatch.setattr(buttons, "_data_dir", lambda: tmp_path)
    assert buttons.mode_file() == tmp_path / MODE_FILE
