"""
State files and contained deletion for the two-press factory reset.

Two small TOML files in DATA_DIR drive the systemd .path units:
- factory_reset.armed   written by the app user on the first long press
- factory_reset.request written by the app user on the confirming press,
                        watched by the root factory-reset unit

Both files are written atomically (mode 644) and read fail-safe: a missing
or malformed file always returns None rather than raising.

Because the root service computes delete targets from config.local.toml
(which the app user can edit), delete_targets only unlinks direct children
of DATA_DIR and never follows a final symlink.
"""
import json
import logging
import math
import os
import tempfile
import tomllib
from collections.abc import Iterable
from pathlib import Path

from gcal_epd.config import LOCAL_CONFIG, feeds_file, output_path, schedule_file
from gcal_epd.domain.factory_reset import Arm, Request
from gcal_epd.infrastructure.display_mode_file import MODE_FILE
from gcal_epd.infrastructure.feeds_file import pending_feeds_path

log = logging.getLogger(__name__)

ARM_FILE = "factory_reset.armed"
REQUEST_FILE = "factory_reset.request"
BOOT_ID_PATH = Path("/proc/sys/kernel/random/boot_id")


def current_boot_id(path: Path = BOOT_ID_PATH) -> str:
    """This boot's kernel UUID, or '' if it cannot be read (fails safe)."""
    try:
        return Path(path).read_text(encoding="utf-8").strip()
    except OSError as e:
        log.warning("Could not read boot_id from %s: %s", path, e)
        return ""


def _read_toml(path: Path) -> dict | None:
    path = Path(path)
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        if path.is_symlink():
            log.warning("%s is a broken symlink; ignoring.", path.name)
        return None
    except OSError as e:
        log.warning("Cannot read %s (%s); ignoring.", path.name, type(e).__name__)
        return None
    try:
        return tomllib.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError):
        log.warning("%s is not valid TOML; ignoring.", path.name)
        return None


def _nonempty_str(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _finite_float(value: object) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
        return float(value)
    return None


def _atomic_write(path: Path, text: str) -> None:
    """Write atomically via a same-directory temp file, mode 644."""
    path = Path(path)
    fd, tmp_name = tempfile.mkstemp(
        dir=path.parent, prefix=f".{path.name}.", suffix=".tmp",
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(tmp_path, 0o644)
        os.replace(tmp_path, path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def _unlink(path: Path) -> bool:
    try:
        Path(path).unlink()
        return True
    except FileNotFoundError:
        return False


def read_arm(path: Path) -> Arm | None:
    """Read an arm file; None if missing or malformed."""
    data = _read_toml(path)
    if data is None:
        return None
    boot_id = _nonempty_str(data.get("boot_id"))
    expires = _finite_float(data.get("expires"))
    token = _nonempty_str(data.get("token"))
    if boot_id is None or expires is None or token is None:
        log.warning("%s is missing required fields; ignoring.", Path(path).name)
        return None
    return Arm(boot_id=boot_id, expires=expires, token=token)


def write_arm(path: Path, arm: Arm) -> None:
    if not math.isfinite(arm.expires):
        raise ValueError("arm.expires must be finite")
    text = (
        f"boot_id = {json.dumps(arm.boot_id)}\n"
        f"expires = {arm.expires!r}\n"
        f"token = {json.dumps(arm.token)}\n"
    )
    _atomic_write(path, text)


def clear_arm(path: Path) -> bool:
    """Delete the arm file if present; True if one was removed."""
    return _unlink(path)


def read_request(path: Path) -> Request | None:
    """Read a reset request file; None if missing or malformed."""
    data = _read_toml(path)
    if data is None:
        return None
    boot_id = _nonempty_str(data.get("boot_id"))
    at = _finite_float(data.get("at"))
    if boot_id is None or at is None:
        log.warning("%s is missing required fields; ignoring.", Path(path).name)
        return None
    return Request(boot_id=boot_id, at=at)


def write_request(path: Path, req: Request) -> None:
    if not math.isfinite(req.at):
        raise ValueError("req.at must be finite")
    text = (
        f"boot_id = {json.dumps(req.boot_id)}\n"
        f"at = {req.at!r}\n"
    )
    _atomic_write(path, text)


def clear_request(path: Path) -> bool:
    """Delete the reset request file if present; True if one was removed."""
    return _unlink(path)


def reset_targets(config: dict, data: Path) -> list[Path]:
    """Files in DATA_DIR that a factory reset clears.

    Must be called before config.local.toml is deleted, because that file
    can rename feeds_file, schedule_file or output_path.
    """
    data = Path(data)
    feeds = feeds_file(config, data)
    candidates: list[Path] = [
        feeds,
        pending_feeds_path(feeds),
        schedule_file(config, data),
        data / MODE_FILE,
        data / LOCAL_CONFIG,
    ]
    preview = output_path(config, data)
    if preview:
        candidates.append(Path(preview))
    candidates.append(data / ARM_FILE)

    seen: set[Path] = set()
    unique: list[Path] = []
    for p in candidates:
        if p not in seen:
            seen.add(p)
            unique.append(p)
    return unique


def delete_targets(paths: Iterable[Path], data: Path) -> list[Path]:
    """Unlink only direct children of `data`; anything outside is logged and skipped.

    Uses unlink() directly so a symlink inside `data` is unlinked itself
    rather than following it to a target outside `data`.
    """
    data = Path(data)
    data_root = data.resolve()
    deleted: list[Path] = []
    for raw in paths:
        target = Path(raw)
        name = target.name
        if not name or name in (".", "..") or "/" in name or os.sep in name:
            log.warning("Skipping unsafe reset target %s.", target)
            continue
        if target.parent != data and target.parent.is_symlink():
            log.warning("Skipping reset target via symlinked parent %s.", target)
            continue
        if target.parent.resolve() != data_root:
            log.warning("Skipping reset target outside data dir: %s.", target)
            continue
        direct = data_root / name
        try:
            direct.unlink()
        except FileNotFoundError:
            continue
        except OSError as e:
            log.warning("Could not delete %s: %s", target, e)
            continue
        deleted.append(target)
    return deleted
