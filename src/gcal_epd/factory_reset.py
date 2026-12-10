"""
Root entry point for a confirmed factory reset: `python -m gcal_epd.factory_reset`.

Started by deploy/epd-factory-reset.path when the app user writes
DATA_DIR/factory_reset.request after two confirming long presses. The
request file is deleted first so a stale or malformed request can never
re-trigger the path unit. Targets are resolved before config.local.toml is
removed, then the display shows "Resetting...", data files and saved Wi-Fi
profiles are removed, and the Pi reboots straight into first-run setup.
"""
import argparse
import logging
import subprocess
import time
import tomllib
from pathlib import Path
from typing import Callable

from gcal_epd import config as app_config
from gcal_epd.domain.factory_reset import request_valid
from gcal_epd.infrastructure.factory_reset_files import (
    REQUEST_FILE,
    clear_request,
    current_boot_id,
    delete_targets,
    read_request,
    reset_targets,
)
from gcal_epd.infrastructure.wifi.nmcli import NetworkManager

log = logging.getLogger(__name__)


def _draw_resetting(cfg: dict, data_path: Path) -> None:
    """Push the "Resetting..." screen; imports render/epd lazily."""
    from gcal_epd.config import font_path
    from gcal_epd.epd import push_to_display
    from gcal_epd.infrastructure.panel_lock import PANEL_LOCK
    from gcal_epd.render.frame import frame_offset
    from gcal_epd.render.reset_screens import render_resetting

    img = render_resetting(font_path=font_path(cfg))
    push_to_display(img, frame_offset(cfg), lock=data_path / PANEL_LOCK)


def _load_config_safe(data_path: Path) -> dict:
    """Load config.toml + config.local.toml, falling back to {} if corrupt."""
    try:
        return app_config.load_config(data=data_path)
    except (OSError, tomllib.TOMLDecodeError) as e:
        log.warning("Could not read config (%s); resetting default file names.", e)
        return {}


def main(
    argv: list[str] | None = None,
    *,
    nm: NetworkManager | None = None,
    run=subprocess.run,
    draw: Callable[[], None] | None = None,
    clock: Callable[[], float] = time.monotonic,
    boot_id: str | None = None,
    data: Path | None = None,
) -> int:
    parser = argparse.ArgumentParser(
        description="Reset display data and saved Wi-Fi profiles, then reboot",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help=(
            "Log what would be removed without changing anything, consuming "
            "the request, or rebooting"
        ),
    )
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")  # not at import

    data_path = app_config.DATA_DIR if data is None else Path(data)
    request_path = data_path / REQUEST_FILE

    req = read_request(request_path)
    existed = request_path.exists() or request_path.is_symlink()
    if not args.dry_run:
        # Clear before validating so PathExists= never loops on a bad file.
        cleared = clear_request(request_path)
        existed = existed or cleared

    bid = current_boot_id() if boot_id is None else boot_id
    if not request_valid(req, bid, clock()):
        if not existed:
            log.info("No factory reset request found; nothing to do.")
        else:
            log.warning("Ignoring invalid or stale factory reset request.")
        return 0

    # Compute targets before deleting config.local.toml, which can rename them.
    cfg = _load_config_safe(data_path)
    targets = reset_targets(cfg, data_path)

    if args.dry_run:
        names = ", ".join(p.name for p in targets)
        log.info(
            "Dry-run: would clear %s, draw resetting screen, delete [%s], "
            "delete all saved Wi-Fi connections, and run systemctl reboot.",
            REQUEST_FILE, names,
        )
        return 0

    try:
        if draw is None:
            _draw_resetting(cfg, data_path)
        else:
            draw()
    except Exception as e:
        log.warning("Could not draw the resetting screen (continuing reset): %s", e)

    deleted = delete_targets(targets, data_path)
    log.info("Removed %d data file(s).", len(deleted))

    wifi = NetworkManager() if nm is None else nm
    try:
        removed, failed = wifi.delete_wifi_connections()
        log.info("Removed %d Wi-Fi connection(s) (%d failed).", removed, failed)
    except Exception as e:
        log.warning("Could not delete Wi-Fi connections (continuing reset): %s", e)

    log.info("Factory reset complete; rebooting.")
    result = run(["systemctl", "reboot"], check=False)
    if getattr(result, "returncode", 0) != 0:
        log.error("systemctl reboot exited with status %s.", result.returncode)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
