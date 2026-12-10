"""
What the PiSugar's custom button does: `python -m gcal_epd.buttons <action>`.

    single press   privacy   switch between the calendar and the privacy
                             page (date and weather, no events); cancels a
                             pending factory-reset confirm without toggling
    double press   refresh   redraw what is showing now: the calendar, or
                             the privacy page while that is on; also cancels
                             a pending factory-reset confirm
    long press     reset     first press: show the confirm screen and arm a
                             15 s window; second press within the window:
                             write the root reset request. Waiting or any
                             other press cancels.

pisugar-server notices the press and runs, as root, only
`systemctl start --no-block epd-button@<action>.service`
(deploy/epd-button@.service); that unit runs this module as the app's own
user. Starting a unit that is already running does nothing, so a second
press during an action is absorbed. `power_manager buttons` (run by
install.sh) tells pisugar-server these commands.

The expire action is not a button gesture: epd-reset-armed.path starts
`epd-reset-expire.service`, which runs `buttons expire` to clear a stale
arm file and restore the normal page when the confirm window ends.

The PiSugar's power button is separate and keeps its own job: click and
hold to switch the Pi on, long press to switch it off.
"""
import argparse
import logging
import os
import secrets
import signal
import time
import tomllib
from pathlib import Path

from gcal_epd.domain.factory_reset import (
    START_SLACK,
    WINDOW,
    Arm,
    Request,
    is_armed,
)
from gcal_epd.infrastructure.factory_reset_files import (
    ARM_FILE,
    REQUEST_FILE,
    clear_arm,
    current_boot_id,
    read_arm,
    write_arm,
    write_request,
)
from gcal_epd.infrastructure.panel_lock import PANEL_LOCK, panel_lock

log = logging.getLogger(__name__)

# gesture -> action
GESTURES = {"single": "privacy", "double": "refresh", "long": "reset"}

# Injectable seams for tests (never touch the panel or the real clock).
_clock = time.monotonic
_sleep = time.sleep


def _data_dir() -> Path:
    from gcal_epd.config import DATA_DIR
    return DATA_DIR


def _boot_id() -> str:
    return current_boot_id()


def _push_confirm(img, offset=(0, 0), lock=None, take_lock=True) -> None:
    from gcal_epd.epd import push_to_display
    push_to_display(img, offset, lock=lock, take_lock=take_lock)


def command(action: str) -> str:
    """What pisugar-server runs for an action: one plain command, since it
    joins words with single spaces and loses any quoting."""
    return f"systemctl start --no-block epd-button@{action}.service"


def commands() -> dict[str, str]:
    """gesture -> the command pisugar-server runs for it."""
    return {gesture: command(action) for gesture, action in GESTURES.items()}


def _redraw() -> None:
    """Push the current page (calendar or privacy) without an update check."""
    from gcal_epd import main as app
    app.main(["--display", "--no-setup"])


def refresh() -> None:
    """The timer's refresh, without its update check: a press redraws now.

    While a factory-reset confirm is armed, clear it under the panel lock
    (do not change the privacy mode) and then redraw the current page.
    """
    if _cancel_armed():
        log.info("Button: factory reset cancelled.")
    _redraw()


def mode_file() -> Path:
    from gcal_epd.infrastructure.display_mode_file import MODE_FILE
    return _data_dir() / MODE_FILE


def _cancel_armed() -> bool:
    """If a confirm is armed, clear it under the panel lock; True if cleared."""
    data = _data_dir()
    arm_path = data / ARM_FILE
    with panel_lock(data / PANEL_LOCK):
        arm = read_arm(arm_path)
        if is_armed(arm, _boot_id(), _clock()):
            clear_arm(arm_path)
            return True
    return False


def _clear_unreadable_arm(arm_path: Path, data: Path) -> None:
    """Remove a path that exists but is not a readable Arm (PathExists= loop)."""
    with panel_lock(data / PANEL_LOCK):
        if read_arm(arm_path) is None and os.path.lexists(arm_path):
            clear_arm(arm_path)


def privacy() -> None:
    """Show the other page, then draw it. A double press never undoes the
    privacy page: only this does.

    The switch takes the panel lock: a refresh looks at the mode and draws
    in one hold of it, so the switch lands before that look or after the
    push, never between them (review 56-1). The redraw takes it again.

    While a factory-reset confirm is armed, clear it in that same hold
    instead of toggling, then redraw the page that is already showing.
    """
    from gcal_epd.infrastructure import display_mode_file as dm
    path = mode_file()
    data = _data_dir()
    cancelled = False
    page = None
    with panel_lock(data / PANEL_LOCK):
        if is_armed(read_arm(data / ARM_FILE), _boot_id(), _clock()):
            clear_arm(data / ARM_FILE)
            cancelled = True
        else:
            page = dm.toggle(path)
    if cancelled:
        log.info("Button: factory reset cancelled.")
        _redraw()
        return
    log.info("Button: showing the %s page.", page)
    _redraw()


def reset() -> None:
    """Long press: arm a confirm window, or confirm and request the reset.

    Holds the panel lock for the whole arm path (draw + write) so a single
    press queued behind the confirm screen sees "armed" and cancels. The
    window is counted from when push_to_display returns. A failed push
    leaves the display unarmed.
    """
    data = _data_dir()
    arm_path = data / ARM_FILE
    bid = _boot_id()
    with panel_lock(data / PANEL_LOCK):
        now = _clock()
        arm = read_arm(arm_path)
        if is_armed(arm, bid, now):
            clear_arm(arm_path)
            write_request(data / REQUEST_FILE, Request(boot_id=bid, at=now))
            log.info("Button: factory reset confirmed.")
            return

        from gcal_epd.config import font_path, load_config
        from gcal_epd.render.frame import frame_offset
        from gcal_epd.render.reset_screens import render_reset_confirm

        try:
            cfg = load_config(data=data)
        except (OSError, tomllib.TOMLDecodeError) as e:
            log.warning("Could not read config (%s); using defaults.", e)
            cfg = {}
        img = render_reset_confirm(WINDOW, font_path=font_path(cfg))
        _push_confirm(img, frame_offset(cfg), take_lock=False)
        # Count the window from when the panel finished, not from the press.
        write_arm(
            arm_path,
            Arm(boot_id=bid, expires=_clock() + WINDOW, token=secrets.token_hex(8)),
        )
        log.info("Button: factory reset armed for %ss.", WINDOW)


def expire() -> None:
    """Clear an expired, stale or invalid arm file; redraw only on a clean expiry.

    Started by epd-reset-armed.path. Polls until the advertised expiry plus
    START_SLACK, or until the arm file is gone / replaced (then exit without
    drawing so a newer confirm keeps its screen). SIGTERM (TimeoutStartSec)
    and a try/finally clear an arm we still own so PathExists= cannot loop.
    """
    data = _data_dir()
    arm_path = data / ARM_FILE
    terminating: list[bool] = []
    token: str | None = None
    deadline: float | None = None

    def _on_sigterm(signum, frame) -> None:
        terminating.append(True)
        raise SystemExit(0)

    previous = signal.signal(signal.SIGTERM, _on_sigterm)
    try:
        arm = read_arm(arm_path)
        if arm is None:
            if os.path.lexists(arm_path):
                _clear_unreadable_arm(arm_path, data)
            return

        bid = _boot_id()
        if arm.boot_id != bid:
            with panel_lock(data / PANEL_LOCK):
                current = read_arm(arm_path)
                if current is not None and current.boot_id == arm.boot_id:
                    clear_arm(arm_path)
                    log.info(
                        "Button: cleared stale factory-reset arm from another boot.",
                    )
            return

        token = arm.token
        now = _clock()
        if arm.expires - now > WINDOW:
            with panel_lock(data / PANEL_LOCK):
                current = read_arm(arm_path)
                if current is not None and current.token == token:
                    clear_arm(arm_path)
                    log.info("Button: cleared invalid factory-reset arm.")
            return

        deadline = arm.expires + START_SLACK
        while _clock() <= deadline:
            _sleep(0.5)
            current = read_arm(arm_path)
            if current is None:
                if os.path.lexists(arm_path):
                    _clear_unreadable_arm(arm_path, data)
                return
            if current.token != token:
                return

        should_redraw = False
        with panel_lock(data / PANEL_LOCK):
            current = read_arm(arm_path)
            if current is not None and current.token == token:
                clear_arm(arm_path)
                should_redraw = True
        if should_redraw:
            log.info("Button: factory reset window expired.")
            _redraw()
    finally:
        signal.signal(signal.SIGTERM, previous)
        current = read_arm(arm_path)
        if current is None:
            if os.path.lexists(arm_path):
                _clear_unreadable_arm(arm_path, data)
        elif token is not None and current.token == token:
            now = _clock()
            expired = deadline is not None and now > deadline
            invalid = current.expires - now > WINDOW
            if terminating or expired or invalid:
                clear_arm(arm_path)


ACTIONS = {
    "privacy": privacy,
    "refresh": refresh,
    "reset": reset,
    "expire": expire,
}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run a PiSugar button action")
    parser.add_argument("action", choices=sorted(ACTIONS))
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")  # not at import
    ACTIONS[args.action]()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
