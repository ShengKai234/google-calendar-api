"""The checks release.yml and release-please.yml run before publishing a tag.

Real git repositories, and a stub `gh` that answers from files.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / ".github" / "scripts" / "release_guard.py"
STUB = """#!{python}
import os, pathlib, sys
state = pathlib.Path(os.environ["STUB_DIR"])
name = "prs.json" if sys.argv[1:3] == ["pr", "list"] else "releases.txt"
if (state / "fail").exists():
    sys.exit(1)
sys.stdout.write((state / name).read_text())
"""
PENDING = ["autorelease: pending"]
TAGGED = ["autorelease: tagged"]


class Repo:
    def __init__(self, root):
        self.path = root / "repo"
        self.stub = root / "stub"
        self.path.mkdir()
        self.stub.mkdir()
        gh = self.stub / "gh"
        gh.write_text(STUB.format(python=sys.executable))
        gh.chmod(0o755)
        self.env = {
            "PATH": f"{self.stub}{os.pathsep}{os.environ['PATH']}",
            "HOME": str(root),
            "STUB_DIR": str(self.stub),
            "GITHUB_REPOSITORY": "owner/repo",
            "GIT_CONFIG_NOSYSTEM": "1",
        }
        self.prs()
        self.releases()
        self.git("init", "-q", "-b", "develop")
        self.commit("start")

    def git(self, *args):
        ident = ["-c", "user.name=t", "-c", "user.email=owner@example.com"]
        done = subprocess.run(["git", *ident, *args], cwd=self.path, env=self.env,
                              check=True, capture_output=True, text=True)
        return done.stdout.strip()

    def commit(self, message, version=None):
        if version:
            (self.path / ".release-please-manifest.json").write_text(json.dumps({".": version}))
        (self.path / "log").open("a").write(message + "\n")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message)
        return self.git("rev-parse", "HEAD")

    def merge_release(self, version):
        """A release PR merged with a merge commit, as on GitHub."""
        self.git("switch", "-q", "-c", f"release-{version}")
        branch_head = self.commit(f"release {version}", version)
        self.git("switch", "-q", "develop")
        self.git("merge", "-q", "--no-ff", "-m", f"merge {version}", f"release-{version}")
        return self.git("rev-parse", "HEAD"), branch_head

    def publish_ref(self):
        self.git("update-ref", "refs/remotes/origin/develop", "refs/heads/develop")

    def prs(self, *items):
        data = [{"mergeCommit": {"oid": oid}, "labels": [{"name": n} for n in labels]}
                for oid, labels in items]
        (self.stub / "prs.json").write_text(json.dumps(data))

    def releases(self, *drafts):
        (self.stub / "releases.txt").write_text("".join(f"{d}\n" for d in drafts))

    def guard(self, *args):
        self.publish_ref()
        return subprocess.run([sys.executable, str(SCRIPT), *args], cwd=self.path,
                              env=self.env, capture_output=True, text=True)


@pytest.fixture
def repo(tmp_path):
    made = Repo(tmp_path)
    made.commit("add release-please", "0.6.0")
    return made


def check(repo, commit, *extra):
    repo.git("checkout", "-q", "--detach", commit)
    done = repo.guard("check-tag", "v0.7.0", *extra)
    repo.git("switch", "-q", "develop")
    return done


def test_the_merge_commit_of_the_release_pr_passes(repo):
    merge, _ = repo.merge_release("0.7.0")
    assert check(repo, merge).returncode == 0


def test_a_later_commit_with_the_same_version_fails(repo):
    merge, _ = repo.merge_release("0.7.0")
    done = check(repo, repo.commit("later"))
    assert done.returncode == 1
    assert merge in done.stderr


def test_the_release_branch_commit_fails(repo):
    _, branch_head = repo.merge_release("0.7.0")
    assert check(repo, branch_head).returncode == 1


def test_a_squashed_or_handmade_version_commit_passes(repo):
    assert check(repo, repo.commit("set 0.7.0", "0.7.0")).returncode == 0


def test_a_version_develop_never_set_fails(repo):
    done = check(repo, repo.commit("no bump"))
    assert done.returncode == 1
    assert "0.7.0" in done.stderr


def test_a_hand_pushed_tag_waits_for_release_please(repo):
    merge, _ = repo.merge_release("0.7.0")
    repo.prs((merge, PENDING))
    done = check(repo, merge, "--by-hand")
    assert done.returncode == 1
    assert "release-please" in done.stderr
    assert check(repo, merge).returncode == 0  # release-please's own call


def test_a_hand_pushed_tag_passes_once_release_please_is_done(repo):
    merge, _ = repo.merge_release("0.7.0")
    repo.prs((merge, TAGGED))
    assert check(repo, merge, "--by-hand").returncode == 0


def test_a_failed_pr_lookup_stops_a_hand_pushed_tag(repo):
    merge, _ = repo.merge_release("0.7.0")
    (repo.stub / "fail").touch()
    assert check(repo, merge, "--by-hand").returncode != 0


@pytest.mark.parametrize("drafts", [("true",), ()], ids=["draft", "tag-only"])
@pytest.mark.parametrize("labels", [PENDING, [], TAGGED],
                         ids=["pending", "label-removed", "tagged"])
def test_resume_names_the_tag_release_please_left_behind(repo, drafts, labels):
    merge, _ = repo.merge_release("0.7.0")
    repo.git("tag", "v0.7.0", merge)
    repo.prs((merge, labels))
    repo.releases(*drafts)
    done = repo.guard("resume")
    unfinished = "" if labels == TAGGED else "unfinished=true\n"
    assert (done.returncode, done.stdout) == (0, "tag=v0.7.0\n" + unfinished)


@pytest.mark.parametrize("labels, tag, drafts", [
    (PENDING, False, ()),         # nothing made yet: release-please retries
    (PENDING, True, ("false",)),  # already published
], ids=["no-tag", "published"])
def test_resume_does_nothing(repo, labels, tag, drafts):
    merge, _ = repo.merge_release("0.7.0")
    if tag:
        repo.git("tag", "v0.7.0", merge)
    repo.prs((merge, labels))
    repo.releases(*drafts)
    done = repo.guard("resume")
    assert (done.returncode, done.stdout) == (0, "")


def test_resume_does_nothing_before_the_first_release(repo):
    repo.git("tag", "v0.6.0", "HEAD~1")
    done = repo.guard("resume")
    assert (done.returncode, done.stdout) == (0, "")


def test_resume_hands_a_wrong_tag_to_release_yml_to_refuse(repo):
    merge, _ = repo.merge_release("0.7.0")
    repo.git("tag", "v0.7.0", repo.commit("later"))
    repo.prs((merge, PENDING))
    assert repo.guard("resume").stdout == "tag=v0.7.0\nunfinished=true\n"


def test_resume_refuses_two_releases_for_one_tag(repo):
    merge, _ = repo.merge_release("0.7.0")
    repo.git("tag", "v0.7.0", merge)
    repo.prs((merge, PENDING))
    repo.releases("true", "true")
    assert repo.guard("resume").returncode == 1


def test_preflight_passes_without_a_tag_or_with_a_right_one(repo):
    merge, _ = repo.merge_release("0.7.0")
    assert repo.guard("preflight").returncode == 0
    repo.git("tag", "v0.7.0", merge)
    assert repo.guard("preflight").returncode == 0


def test_preflight_stops_on_a_tag_at_another_commit(repo):
    _, branch_head = repo.merge_release("0.7.0")
    repo.git("tag", "v0.7.0", branch_head)
    done = repo.guard("preflight")
    assert done.returncode == 1
    assert "v0.7.0" in done.stderr


def test_preflight_ignores_the_version_released_before_the_manifest(repo):
    repo.git("tag", "v0.6.0", "HEAD~1")
    assert repo.guard("preflight").returncode == 0


@pytest.mark.parametrize("annotated", [False, True], ids=["light", "annotated"])
def test_the_tag_on_github_must_still_be_the_built_commit(repo, tmp_path, annotated):
    merge, _ = repo.merge_release("0.7.0")
    repo.git("init", "-q", "--bare", str(tmp_path / "origin.git"))
    repo.git("remote", "add", "origin", str(tmp_path / "origin.git"))
    repo.git("tag", *(["-a", "-m", "t"] if annotated else []), "v0.7.0", merge)
    repo.git("push", "-q", "origin", "develop", "v0.7.0")
    assert repo.guard("check-remote-tag", "v0.7.0").returncode == 0
    later = repo.commit("later")
    assert repo.guard("check-remote-tag", "v0.7.0").returncode == 1  # HEAD differs
    repo.git("checkout", "-q", "--detach", merge)
    repo.git("push", "-q", "-f", "origin", f"{later}:refs/tags/v0.7.0")
    assert repo.guard("check-remote-tag", "v0.7.0").returncode == 1  # moved
    repo.git("push", "-q", "origin", ":refs/tags/v0.7.0")
    assert repo.guard("check-remote-tag", "v0.7.0").returncode == 1  # deleted


def workflow(name):
    return (SCRIPT.parents[1] / "workflows" / name).read_text(encoding="utf-8")


def test_release_yml_checks_the_tag_after_uploading_and_before_publishing():
    text = workflow("release.yml")
    assert "BY_HAND: ${{ !inputs.tag && '--by-hand' || '' }}" in text
    create = text.index("gh release create")
    upload = text.index("gh release upload")
    publish = text.index("--draft=false")
    assert "--draft" in text[create:upload] and "--verify-tag" in text[create:upload]
    assert create < upload < text.index("release_guard.py check-remote-tag") < publish


def test_release_please_yml_looks_for_a_left_release_before_and_after():
    text = workflow("release-please.yml")
    action = text.index("release-please-action@")
    assert text.index("release_guard.py preflight") < text.index("release_guard.py resume") < action
    assert "if: ${{ !steps.before.outputs.unfinished }}" in text
    after = text[action:]
    assert after.index("git fetch --force --tags origin develop") < after.index("release_guard.py resume")
