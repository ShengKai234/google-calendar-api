"""Only feat, fix and breaking changes may open a release PR.

release-please skips the PR when its release notes are empty, and the notes
hold the types in a visible changelog section (plus breaking changes). A type
that is not listed is dropped, so every type used here is listed.
"""

import json
from pathlib import Path

CONFIG = Path(__file__).resolve().parents[1] / "release-please-config.json"
HIDDEN = ("docs", "perf", "revert", "deps", "build", "chore", "ci", "refactor", "style", "test")


def sections():
    return json.loads(CONFIG.read_text(encoding="utf-8"))["changelog-sections"]


def test_only_feat_and_fix_are_visible():
    assert [s["type"] for s in sections() if not s.get("hidden")] == ["feat", "fix"]


def test_the_other_types_are_listed_as_hidden():
    assert sorted(s["type"] for s in sections() if s.get("hidden")) == sorted(HIDDEN)
