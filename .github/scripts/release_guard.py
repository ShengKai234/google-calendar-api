"""Checks around release-please. Standard library, git and gh only.

check-tag vX.Y.Z [--by-hand]   (release.yml, with the tag checked out)
    HEAD must be the commit on develop that changed the release-please
    manifest to X.Y.Z. A run started by hand also stops while release-please
    has not finished that release: its merged release PR has no
    "autorelease: tagged" label.
check-remote-tag vX.Y.Z        (release.yml, just before publishing)
    The tag on GitHub must still be HEAD.
preflight                      (release-please.yml, before release-please)
    An existing tag for develop's version must be on its release commit.
resume                         (release-please.yml)
    Prints "tag=vX.Y.Z" when that tag exists and is not published. It goes by
    the releases, not by labels: a label can be set before anything is. Adds
    "unfinished=true" while release-please would try to make the release
    again, which could leave a second draft.
"""

import json
import os
import subprocess
import sys

MANIFEST = ".release-please-manifest.json"
DEVELOP = "origin/develop"
TAGGED = "autorelease: tagged"


def run(*command, env=None):
    return subprocess.run(command, check=True, capture_output=True, text=True,
                          env=env).stdout


def version_at(commit):
    """The manifest's version at a commit, or None where there is no manifest."""
    try:
        return json.loads(run("git", "show", f"{commit}:{MANIFEST}"))["."]
    except subprocess.CalledProcessError:
        return None


def release_commit(version):
    """The commit on develop that changed the version to this one, or None.

    Adding the manifest is not a change: that version was released before.
    """
    log = run("git", "log", "--first-parent", "--format=%H", DEVELOP, "--", MANIFEST)
    for commit in log.split():
        before = version_at(f"{commit}^")
        if version_at(commit) == version and before not in (None, version):
            return commit
    return None


def unfinished_commits():
    """Merge commits of the release PRs release-please has not finished."""
    prs = json.loads(run(
        "gh", "pr", "list", "--repo", os.environ["GITHUB_REPOSITORY"],
        "--state", "merged", "--base", "develop",
        "--head", "release-please--branches--develop",
        "--limit", "20", "--json", "mergeCommit,labels"))
    return {pr["mergeCommit"]["oid"] for pr in prs
            if TAGGED not in [label["name"] for label in pr["labels"]]}


def check_tag(tag, by_hand):
    version = tag.removeprefix("v")
    wanted = release_commit(version)
    head = run("git", "rev-parse", "HEAD").strip()
    if wanted is None:
        sys.exit(f"No commit on develop changed {MANIFEST} to {version}.")
    if head != wanted:
        sys.exit(f"Tag {tag} is on {head}, but develop set {version} in {wanted}.")
    if by_hand and wanted in unfinished_commits():
        sys.exit(f"release-please has not finished {tag}: its own run publishes it. "
                 "See docs/DEPLOYMENT.md if that run failed.")


def check_remote_tag(tag):
    ref = f"refs/tags/{tag}"
    found = dict(line.split("\t")[::-1] for line in run(
        "git", "ls-remote", "origin", ref, f"{ref}^{{}}").splitlines())
    there = found.get(f"{ref}^{{}}", found.get(ref))  # ^{}: an annotated tag's commit
    head = run("git", "rev-parse", "HEAD").strip()
    if there != head:
        sys.exit(f"Tag {tag} on GitHub is {there or 'gone'}, but the files are from {head}.")


def current_tag():
    """(tag, its release commit) for develop's version if the tag exists."""
    version = version_at(DEVELOP)
    wanted = version and release_commit(version)
    if not wanted or not run("git", "tag", "--list", f"v{version}").strip():
        return None, None
    return f"v{version}", wanted


def preflight():
    tag, wanted = current_tag()
    if tag:
        there = run("git", "rev-parse", f"refs/tags/{tag}^{{commit}}").strip()
        if there != wanted:
            sys.exit(f"Tag {tag} is on {there}, but its release commit is {wanted}. "
                     "Delete the tag (and any draft), then run this again.")


def resume():
    tag, wanted = current_tag()
    if not tag:
        return  # nothing was made: release-please's next run does it all
    drafts = run(
        "gh", "api", "--paginate",
        f"repos/{os.environ['GITHUB_REPOSITORY']}/releases?per_page=100",
        "--jq", ".[] | select(.tag_name == env.TAG) | .draft",
        env={**os.environ, "TAG": tag}).split()
    if len(drafts) > 1:
        sys.exit(f"More than one release for {tag}: delete the extra one by hand.")
    if drafts != ["false"]:
        print(f"tag={tag}")
        if wanted in unfinished_commits():
            print("unfinished=true")


def main(argv):
    if argv[:1] == ["check-tag"] and len(argv) in (2, 3):
        check_tag(argv[1], argv[2:] == ["--by-hand"])
    elif argv[:1] == ["check-remote-tag"] and len(argv) == 2:
        check_remote_tag(argv[1])
    elif argv == ["preflight"]:
        preflight()
    elif argv == ["resume"]:
        resume()
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
