"""Checks around release-please. Standard library, git and gh only.

check-tag vX.Y.Z [--by-hand]   (release.yml, with the tag checked out)
    HEAD must be the commit on develop that changed the release-please
    manifest to X.Y.Z. A tag pushed by hand also stops while release-please
    has not finished that release.
resume                         (release-please.yml)
    Prints "tag=vX.Y.Z" when release-please left a tag unpublished.

"Not finished": the merged release PR has no "autorelease: tagged" label.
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


def resume():
    version = version_at(DEVELOP)
    wanted = version and release_commit(version)
    if not wanted or wanted not in unfinished_commits():
        return
    tag = f"v{version}"
    if not run("git", "tag", "--list", tag).strip():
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


def main(argv):
    if argv[:1] == ["check-tag"] and len(argv) in (2, 3):
        check_tag(argv[1], argv[2:] == ["--by-hand"])
    elif argv == ["resume"]:
        resume()
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
