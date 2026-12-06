"""Tests for factory reset arm/request files and contained target deletion."""
import stat
from pathlib import Path

import pytest

from gcal_epd.config import load_config
from gcal_epd.domain.factory_reset import Arm, Request
from gcal_epd.infrastructure.factory_reset_files import (
    ARM_FILE,
    REQUEST_FILE,
    clear_arm,
    clear_request,
    current_boot_id,
    delete_targets,
    read_arm,
    read_request,
    reset_targets,
    write_arm,
    write_request,
)

BOOT = "11111111-2222-3333-4444-555555555555"


def test_file_name_constants():
    assert ARM_FILE == "factory_reset.armed"
    assert REQUEST_FILE == "factory_reset.request"


def test_current_boot_id_reads_and_strips_fake_path(tmp_path):
    fake = tmp_path / "boot_id"
    fake.write_text(f"{BOOT}\n", encoding="utf-8")
    assert current_boot_id(fake) == BOOT


def test_current_boot_id_missing_returns_empty(tmp_path, caplog):
    assert current_boot_id(tmp_path / "missing") == ""
    assert caplog.text


# --- arm file ---

def test_arm_round_trip_atomic_mode_and_clear(tmp_path):
    path = tmp_path / ARM_FILE
    arm = Arm(boot_id=BOOT, expires=123.45, token="tok-abc")
    write_arm(path, arm)

    assert read_arm(path) == arm
    assert stat.S_IMODE(path.stat().st_mode) == 0o644
    assert not list(tmp_path.glob("*.tmp"))

    assert clear_arm(path) is True
    assert not path.exists()
    assert clear_arm(path) is False
    assert read_arm(path) is None


@pytest.mark.parametrize("content", [
    "not toml [[[",
    "",
    'boot_id = "b"\n',
    'boot_id = ""\nexpires = 10.0\ntoken = "t"\n',
    'boot_id = "b"\nexpires = true\ntoken = "t"\n',
    'boot_id = "b"\nexpires = "10"\ntoken = "t"\n',
    'boot_id = "b"\nexpires = nan\ntoken = "t"\n',
    'boot_id = "b"\nexpires = inf\ntoken = "t"\n',
    'boot_id = "b"\nexpires = 10.0\ntoken = ""\n',
    'boot_id = 123\nexpires = 10.0\ntoken = "t"\n',
])
def test_read_arm_malformed_returns_none(tmp_path, content):
    path = tmp_path / ARM_FILE
    path.write_text(content, encoding="utf-8")
    assert read_arm(path) is None


def test_read_arm_missing_bad_utf8_and_dangling_symlink(tmp_path):
    assert read_arm(tmp_path / ARM_FILE) is None

    bad = tmp_path / "bad_utf8"
    bad.write_bytes(b'boot_id = "\xff\xfe"\n')
    assert read_arm(bad) is None

    link = tmp_path / "dangling"
    link.symlink_to(tmp_path / "gone")
    assert read_arm(link) is None


# --- request file ---

def test_request_round_trip_atomic_mode_and_clear(tmp_path):
    path = tmp_path / REQUEST_FILE
    req = Request(boot_id=BOOT, at=456.75)
    write_request(path, req)

    assert read_request(path) == req
    assert stat.S_IMODE(path.stat().st_mode) == 0o644
    assert not list(tmp_path.glob("*.tmp"))

    assert clear_request(path) is True
    assert not path.exists()
    assert clear_request(path) is False
    assert read_request(path) is None


@pytest.mark.parametrize("content", [
    "broken [[[",
    "",
    'boot_id = "b"\n',
    'boot_id = ""\nat = 10.0\n',
    'boot_id = "b"\nat = false\n',
    'boot_id = "b"\nat = "10"\n',
    'boot_id = "b"\nat = nan\n',
    'boot_id = "b"\nat = inf\n',
])
def test_read_request_malformed_returns_none(tmp_path, content):
    path = tmp_path / REQUEST_FILE
    path.write_text(content, encoding="utf-8")
    assert read_request(path) is None


def test_read_request_bad_utf8_and_dangling_symlink(tmp_path):
    bad = tmp_path / "bad_utf8"
    bad.write_bytes(b'boot_id = "\xff\xfe"\n')
    assert read_request(bad) is None

    link = tmp_path / "dangling"
    link.symlink_to(tmp_path / "gone")
    assert read_request(link) is None


# --- reset_targets ---

def test_reset_targets_default_names(tmp_path):
    targets = reset_targets({}, tmp_path)
    assert targets == [
        tmp_path / "ics_feeds.toml",
        tmp_path / "ics_feeds.pending.toml",
        tmp_path / "power_schedule.toml",
        tmp_path / "display_mode.toml",
        tmp_path / "config.local.toml",
        tmp_path / "preview.png",
        tmp_path / ARM_FILE,
    ]


def test_reset_targets_honours_config_local_overrides(tmp_path):
    (tmp_path / "config.local.toml").write_text(
        '[[sources]]\n'
        'type = "ics"\n'
        'feeds_file = "custom_feeds.toml"\n'
        '\n'
        '[power]\n'
        'schedule_file = "custom_schedule.toml"\n'
        '\n'
        '[display]\n'
        'output_path = "custom_preview.png"\n',
        encoding="utf-8",
    )
    cfg = load_config(data=tmp_path)
    targets = reset_targets(cfg, tmp_path)
    assert tmp_path / "custom_feeds.toml" in targets
    assert tmp_path / "custom_feeds.pending.toml" in targets
    assert tmp_path / "custom_schedule.toml" in targets
    assert tmp_path / "custom_preview.png" in targets
    assert tmp_path / "display_mode.toml" in targets
    assert tmp_path / "config.local.toml" in targets
    assert tmp_path / ARM_FILE in targets


def test_reset_targets_empty_output_path_omitted(tmp_path):
    targets = reset_targets({"display": {"output_path": ""}}, tmp_path)
    assert tmp_path not in targets
    assert Path("") not in targets


# --- delete_targets + containment ---

def test_delete_targets_removes_existing_and_ignores_missing(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    a = data / "ics_feeds.toml"
    b = data / "display_mode.toml"
    missing = data / "power_schedule.toml"
    a.write_text("x")
    b.write_text("y")

    deleted = delete_targets([a, missing, b], data)
    assert deleted == [a, b]
    assert not a.exists()
    assert not b.exists()


def test_delete_targets_containment_skips_escapes(tmp_path, caplog):
    """Paths escaping DATA_DIR via .., absolute paths or symlinked parents are skipped."""
    data = tmp_path / "data"
    data.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()

    sibling = tmp_path / "sibling.txt"
    sibling.write_text("keep-sibling")
    outside_file = outside / "victim.txt"
    outside_file.write_text("keep-outside")
    sub = data / "sub"
    sub.mkdir()
    nested = sub / "nested.txt"
    nested.write_text("keep-nested")
    link_dir = data / "link_dir"
    link_dir.symlink_to(outside)
    link_to_data = tmp_path / "link_to_data"
    link_to_data.symlink_to(data)
    inside = data / "inside.txt"
    inside.write_text("keep-via-link-parent")

    candidates = [
        data / ".." / "sibling.txt",
        outside_file,
        Path("/etc/hosts"),
        link_dir / "victim.txt",
        link_to_data / "inside.txt",
        nested,
        data / "..",
    ]
    deleted = delete_targets(candidates, data)
    assert deleted == []
    assert sibling.read_text() == "keep-sibling"
    assert outside_file.read_text() == "keep-outside"
    assert nested.read_text() == "keep-nested"
    assert inside.read_text() == "keep-via-link-parent"
    assert caplog.text


def test_delete_targets_unlinks_symlink_without_following(tmp_path):
    """A symlink directly inside DATA_DIR is unlinked itself; its target survives."""
    data = tmp_path / "data"
    data.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("do-not-delete")
    link = data / "ics_feeds.toml"
    link.symlink_to(outside)

    deleted = delete_targets([link], data)
    assert deleted == [link]
    assert not link.is_symlink()
    assert not link.exists()
    assert outside.read_text() == "do-not-delete"
