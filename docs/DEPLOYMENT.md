# Deployment

> Language: **English** · [繁體中文](DEPLOYMENT.zh-TW.md)

How the calendar gets onto a Raspberry Pi and how it is updated: building a
release, publishing it, preparing a new SD card, and installing a release
on a running display. Written to be followed step by step, by a person or
by an AI agent working in this repository.

---

## The pieces

| Piece | Where | Runs on |
|---|---|---|
| Release build | `python -m gcal_epd.build_release` (`src/gcal_epd/build_release.py`, `infrastructure/release/artifacts.py`) | Mac or CI |
| Release PR and tag | `.github/workflows/release-please.yml`, `release-please-config.json`, `.release-please-manifest.json` | GitHub Actions |
| Release workflow | `.github/workflows/release.yml`, called when a release PR is merged (or on a `vX.Y.Z` tag pushed by hand) | GitHub Actions |
| Signing | `deploy/release/sign.sh`, key `~/.ssh/e-pages-release`, public keys in `deploy/release/allowed_signers` | the maintainer's Mac only |
| Card preparation | `deploy/sdcard/prepare.sh` | Mac (or Linux PC) with the card plugged in |
| First boot | `deploy/sdcard/firstboot.sh`, run once by cloud-init | the Pi |
| Release installer | `python3 -m gcal_epd.releases` (`src/gcal_epd/releases.py`, `infrastructure/release/`) | the Pi, as root |
| Over-the-air update | `releases update` (`infrastructure/release/updater.py`), run before each refresh by `epd-update.service` | the Pi, as root |
| Units | `deploy/install.sh` (called by the installer with `--yes`) | the Pi |

A release is published as four files:

| File | Contents |
|---|---|
| `e-pages-<label>.tar.gz` | the committed code (`git archive HEAD`) plus a `RELEASE` file naming it |
| `e-pages-<label>-wheels-cp313-linux_armv6l.tar` | every Python package, prebuilt for the Pi Zero (ARMv6, Python 3.13) |
| `e-pages-<label>-sdcard.zip` | `epd-bundle/` for a new card: the code, `wheels/`, `debs/`, `firstboot.sh` |
| `SHA256SUMS` (+ `SHA256SUMS.sig`) | checksums of the three, and the maintainer's signature on them |

`<label>` is `X.Y.Z` for a commit tagged `vX.Y.Z`, otherwise `X.Y.Z+g<commit>`.

On the Pi, releases live side by side:

```
/opt/e-pages/releases/<label>/   code and its own .venv (root-owned, read-only to the app)
/opt/e-pages/current  -> releases/<label>   what the systemd units run
/opt/e-pages/previous -> releases/<label>   what a rollback returns to
/opt/e-pages/data/               this display's files: ics_feeds.toml, config.local.toml, preview.png
```

The installer builds a release next to the running one, switches `current`
only after the new release imports, opens the GPIO chip as the app's user
and reports its own label, and keeps the previous release for rollback.
`data/` is never replaced by an update.

---

## Set up a new display

What you need: the Pi Zero W/WH with the Waveshare 7.3" (F) panel, a
microSD card (8 GB or more), and a Mac or PC with
[Raspberry Pi Imager](https://www.raspberrypi.com/software/). The Pi needs
no network for the install; Wi-Fi is set from a phone afterwards.

### 1. Write the card with Imager

- Device: **Raspberry Pi Zero** (Zero W/WH).
- OS: **Raspberry Pi OS (other) → Raspberry Pi OS Lite (32-bit)**, the
  Trixie release. Not 64-bit: the Pi Zero has an ARMv6 CPU.
- Customisation:
  - hostname, e.g. `epaper`;
  - a **username** and password (the app runs as this user);
  - time zone;
  - SSH on, with your public key, if you want to log in later;
  - Wi-Fi: optional. Without it, the display opens its own setup hotspot.

When Imager has finished, take the card out and put it back in, so the
computer mounts its boot partition (`/Volumes/bootfs` on a Mac). **Do not
put the card in the Pi yet:** cloud-init reads the settings below only on
the very first boot.

### 2. Add the calendar to the card

From a checkout of this repository, on the same computer:

```bash
bash deploy/sdcard/prepare.sh --release v0.2.0     # a published release
```

or, to install code that is not released yet (a branch under test):

```bash
venv/bin/python -m gcal_epd.build_release          # prints dist/<label>/
bash deploy/sdcard/prepare.sh --bundle dist/<label>/e-pages-<label>-sdcard.zip
```

`prepare.sh` then:

1. copies `epd-bundle/` to the boot partition (about 25 MB);
2. turns SPI (the panel's bus) and I2C (a PiSugar battery's) on in
   `config.txt`;
3. sets the Wi-Fi country in `cmdline.txt` (`--country`, default `TW`);
4. adds to Imager's `user-data`: run `epd-bundle/firstboot.sh` as the
   Imager user, and reboot once it has finished.

Options: `--boot DIR` if the partition is mounted elsewhere;
`--allow-unsigned` for a release not signed yet. It refuses a card that has
booted before, and a release whose signature or checksum does not verify.

### 3. First boot

Eject the card, put it in the Pi, power it on. The first boot takes about
10 minutes on a Pi Zero; the panel stays blank meanwhile:

1. cloud-init creates the user, then runs `firstboot.sh`;
2. `firstboot.sh` installs `debs/` with `dpkg` (Pillow's libraries,
   watchdog, PiSugar's `pisugar-server` and `pisugar-poweroff`), then runs
   the release installer with the bundled wheels and no network.
   pisugar-server is set up for a PiSugar 3, listening on 127.0.0.1 only,
   with no web page (its defaults would let anyone on the network power the
   Pi off). Without a PiSugar it finds no board and the Pi stays always on;
3. the installer builds `/opt/e-pages/releases/<label>`, switches to it and
   installs the systemd units;
4. cloud-init reboots.

After the reboot the panel shows the Wi-Fi setup QR code (or the calendar
setup screen, if Wi-Fi was set in Imager). From there, follow the panel; see
[Wi-Fi setup](../README.md#wi-fi-setup) and
[Calendar feeds](../README.md#calendar-feeds).

Each calendar refresh shares a 90-second fetch budget across feeds and
weather: at most 10 seconds to connect, 30 seconds per read, and a
40-second request deadline including the body. Exhausted sources are
skipped so the panel can draw the results already fetched.

### 4. If the panel stays blank

Put the card back in the computer and read `epd-firstboot.log` on the boot
partition: it ends with `=== done` or with `FAILED ... at line N`. Over SSH:

```bash
sudo cat /var/log/epd-firstboot.log
sudo cloud-init status --long
python3 -m gcal_epd.releases list 2>/dev/null || ls -l /opt/e-pages
journalctl -b -u epd-wifi-setup -u gcal-epd --no-pager | tail -50
```

To run the first boot again, write the card again with Imager and repeat
from step 1 (cloud-init runs `user-data` once per card).

---

## Publish a release

Releases come from `develop`. You do not bump the version or make the tag
yourself.

1. Merge pull requests into `develop` with
   [Conventional Commits](https://www.conventionalcommits.org/) messages.
   Only `feat:`, `fix:` and breaking changes start a release. `feat:` gives
   a minor release and `fix:` a patch one. Before 1.0 a breaking change
   (a `!` after any type, or a `BREAKING CHANGE:` footer) gives a minor
   one. `docs:`, `perf:`, `revert:`, `deps:`, `build:`, `chore:`, `ci:`,
   `refactor:`, `style:` and `test:` start no release and are left out of
   the changelog, unless breaking. So a change that displays must get needs
   a `fix:` or `feat:` commit, a revert or a dependency update too. Git's
   own `Revert "..."` subject starts nothing. A `Release-As: X.Y.Z` footer
   still forces a release. Changelog lines come from commits, those inside
   a merged branch too. A merge commit whose message repeats the PR title
   is listed a second time: leave the body empty when merging
   (`gh pr merge N --merge --body ""`).

2. [release-please](https://github.com/googleapis/release-please-action)
   (`release-please.yml`) keeps one release PR open,
   `chore(develop): release X.Y.Z`. It changes `version` in
   `pyproject.toml`, `CHANGELOG.md` and `.release-please-manifest.json`;
   do not edit those by hand. Because the workflow's own token opened it,
   its CI runs wait for approval: choose **Approve workflows to run** on
   the PR.

3. Merge the release PR when you want to release. release-please tags the
   merge commit `vX.Y.Z`, makes a **draft** GitHub Release and calls
   `release.yml`, which runs the tests, checks that the tag matches
   `pyproject.toml`, builds the four files, uploads them and publishes the
   release as a GitHub **pre-release**: the beta channel. Displays do not
   see a draft.

4. On the maintainer's Mac, sign it:

   ```bash
   bash deploy/release/sign.sh vX.Y.Z
   ```

   It downloads every file, checks each against `SHA256SUMS`, signs
   `SHA256SUMS` and uploads `SHA256SUMS.sig`. From then on, displays on
   the beta channel install it at their next refresh.

5. Once it has run well on the beta display, promote it to stable; stable
   displays then install it at their next check:

   ```bash
   gh release edit vX.Y.Z --prerelease=false --latest
   ```

**If the release build fails**, the tag exists and the release stays a
draft. When the cause was outside the code (a download, GitHub), use
**Re-run failed jobs** on that run, or run the Release workflow on the tag:

```bash
gh workflow run release.yml --ref vX.Y.Z
```

When the code has to change, do not move the tag: merge the fix with a
`fix:` commit, release the next version, and delete the old draft by hand.
The workflow never replaces the files of a published release or of a
signed draft.

**If the release-please job fails after it made the tag**, the same run
finds the unpublished tag and calls `release.yml` for it, and so does any
later push to `develop`, until the current version is published. So a draft
left by a failed build is tried again on each push. While the merged release
PR is not marked `autorelease: tagged`, those runs skip release-please (it
could make a second draft), and running the Release workflow by hand fails.
After the release is published, release-please marks the PR on its next run,
which may show as failed once. If the build can only be fixed by new code,
change that label to `autorelease: tagged` by hand so release-please can
release the fix. If the release is published but the PR has neither
`autorelease: pending` nor `autorelease: tagged`, add `autorelease: tagged`
by hand: release-please no longer finds it.

**A tag is published only from its release commit**: the commit on
`develop` that changed `.release-please-manifest.json` to that version
(merging the release PR does that). `release.yml` fails on a tag anywhere
else, or on one moved while it builds. The Release PR workflow also stops,
before release-please changes anything, while the current version's tag is
on another commit: delete that tag and any draft by hand, then run the
workflow again. If its release PR is already marked `autorelease: tagged`,
change the label back to `autorelease: pending` first. That early check sees `develop` as it was when the run
started. A tag misplaced just after is refused by `release.yml` instead;
repair it the same way.

**Once, in the repository settings** (Actions, General): turn on "Allow
GitHub Actions to create and approve pull requests". No extra secret is
needed. Pushing a `vX.Y.Z` tag by hand still builds and publishes a
pre-release, as a fallback: first set the version in both `pyproject.toml`
and `.release-please-manifest.json` in one commit on `develop`, then tag
that commit. A pushed tag, or a run by hand on a tag, fails while
release-please has not finished that version; leave it to release-please.

### Signing keys, once

Two keys, made before the first release is tagged:

| Key | Kept | Signs |
|---|---|---|
| everyday, `~/.ssh/e-pages-release` | on the maintainer's Mac | every release |
| backup | offline: a password manager, or a USB stick put away | only the release that replaces a lost or leaked everyday key |

A display accepts a release signed by any key listed in the
`allowed_signers` of the release it is **already running**. With the
backup listed from the start, losing the everyday key costs one release,
not a trip to every display.

1. Make both, each with a passphrase:

   ```bash
   ssh-keygen -t ed25519 -f ~/.ssh/e-pages-release -C e-pages-release
   ssh-keygen -t ed25519 -f ~/e-pages-release-backup -C e-pages-release-backup
   ```

2. List both public keys in `deploy/release/allowed_signers`:

   ```bash
   for k in ~/.ssh/e-pages-release ~/e-pages-release-backup; do
       echo "e-pages-release namespaces=\"e-pages-release\" $(cat "$k.pub")"
   done >> deploy/release/allowed_signers
   ```

3. Store the backup: put `~/e-pages-release-backup` (the private file) in
   the password manager or on the USB stick, with its passphrase kept
   apart from it. Then delete it from the Mac:

   ```bash
   rm ~/e-pages-release-backup ~/e-pages-release-backup.pub
   ```

4. Commit `allowed_signers` and tag the first release; every display then
   trusts both keys.

Private keys never go in the repository, CI secrets or a chat. Public keys
are not secret.

### When a key is lost or leaked

Replace the everyday key with one release signed by the backup:

1. Make a new everyday key (step 1 above, first line). In
   `allowed_signers`, replace the old everyday line with the new one; keep
   the backup line.
2. Merge that change with a `fix:` commit, then merge the release PR
   ([Publish a release](#publish-a-release)). When the release is published,
   bring the backup key back onto the Mac for a moment and sign with it:

   ```bash
   bash deploy/release/sign.sh v0.5.0 --key /path/to/e-pages-release-backup
   rm /path/to/e-pages-release-backup
   ```

3. Displays verify it with the backup key they already trust, install it,
   and from then on trust the new everyday key; the old one no longer
   works anywhere. New cards need nothing: `git pull` before `prepare.sh`.
4. If the backup itself was exposed, make a new backup the same way and
   ship it in the next release, signed with the new everyday key.

A display that stays off past this release still trusts only the old
keys: the backup-signed release must stay available until it has updated.
If both keys are lost, every display has to be reinstalled by hand: over
SSH with `deploy/install-release.sh`, or by writing its card again.

### Build without publishing

```bash
venv/bin/python -m gcal_epd.build_release             # dist/<label>/
venv/bin/python -m gcal_epd.build_release --out DIR
```

It builds the committed `HEAD` (uncommitted edits are left out, with a
warning) and needs the network: piwheels, PyPI and the Raspberry Pi OS
archive. Running the Release workflow by hand on the Actions tab, on a
branch, does the same and keeps the files as a workflow artifact. Run on a
tag, it publishes that tag.

### When a .deb download fails

`deploy/sdcard/debs.lock` pins each `.deb` a new card needs, with its
SHA-256. The archive keeps only the newest version, so a pin breaks after a
security update. Re-pin, review the diff, commit (as `fix:`, so that it
gets released):

```bash
venv/bin/python -m gcal_epd.build_release --refresh-debs
git diff deploy/sdcard/debs.lock
```

The PiSugar packages are pinned by URL (PiSugar's GitHub releases) and
left alone by `--refresh-debs`: to move to a newer version, change both
URLs and SHA-256 by hand and test the card.

---

## Update a running display

### Automatic updates

A display installed as a release updates itself. Every refresh of
`gcal-epd.service`, morning and evening, from the timer, at boot or with
`sudo systemctl start gcal-epd.service`, first runs `epd-update.service`
(`python3 -m gcal_epd.releases update`) and then draws the panel, so the
panel always shows the newest release (`gcal-epd.service` has
`Wants=epd-update.service`, which is ordered `Before=` it). The refresh
runs whatever the check did: nothing new, updated, or failed (offline,
say). Running `gcal_epd.main` yourself does not check.
With nothing new the check takes a few seconds before the refresh; an
update may run for up to 15 minutes (see [Time limits](#time-limits)), and
the panel keeps the previous calendar until it is done. It has no clock of its own, so a Pi
that was off or booted with a stale clock still checks at its next
refresh. On a PiSugar battery the power manager stays on while the check
or the refresh runs, and while one waits to start, for up to 5 minutes
after the last one ended, so a stuck queue cannot drain the battery.
Releases that had a daily `epd-update.timer` (19:01) lose it when they
update to this one. It:

1. lists the repository's releases on GitHub;
2. picks the newest one for the display's channel that is newer than the
   running release (never an older one) and has not failed here before;
3. checks `SHA256SUMS.sig` against the `allowed_signers` of the **running**
   release, then every file against `SHA256SUMS`; an unsigned release
   waits until it is signed;
4. builds and switches to it, like any install (the old release keeps
   running until the new one imports);
5. renders the calendar once with it, as the app's user, without touching
   the panel. If that crashes or hangs, it rolls back to the previous
   release and never tries this one again. A release whose build fails
   three times is given up too.

Then the refresh that was waiting for it draws the panel with the new
release (an update started by hand starts one); a battery Pi powers off
after that refresh.

### Time limits

Each unit has its own run-time limit (`TimeoutStartSec`), counted from
that unit's own start; when it is reached, systemd stops the unit's whole
process group (pip and the build included). Waiting in the queue does not
count: the power manager bounds that.

| What | Limit | When it is reached |
|---|---|---|
| `epd-update.service`: check, download, verify, build, test render | 15 min (7–12 min seen on a Pi Zero) | the Pi goes back to the release it was running (units included); counts as one failed try, and a release is given up after 3; leftovers are removed at the next check; the refresh still runs, with the old release |
| `gcal-epd.service`: fetch calendars and weather, draw the panel | 3 min | stopped; the power manager powers off as after any refresh |
| `epd-power.service` setup: clock from the RTC, schedule | 2 min | stopped; Wi-Fi setup and the refresh go on |
| `epd-button@.service`: a PiSugar button action (at most one refresh) | 3 min | stopped; the power manager powers off as after any refresh |
| `epd-factory-reset.service`: clear data, wipe Wi-Fi, reboot | 3 min | stopped; a partial wipe may need another long-press reset |
| `epd-reset-expire.service`: confirm window, then one redraw | 4 min | stopped; clears an arm file it still owns so the path unit cannot loop |
| a refresh or update check waiting to start | 5 min after the last unit ended (or boot) | the power manager no longer stays on for it |

### Channel

| Channel | Takes | For |
|---|---|---|
| `stable` (default) | full releases | friends' displays |
| `beta` | pre-releases too | the maintainer's own display |

Set it per display in `/opt/e-pages/data/config.local.toml`:

```toml
[update]
channel = "beta"      # or "stable"
enabled = true        # false: no automatic updates
```

### Check and update by hand

```bash
P="sudo env PYTHONPATH=/opt/e-pages/current/src python3 -m gcal_epd.releases"
$P status               # running release, channel, last check and its result
$P update --check       # is there a newer release?
$P update               # update now (also with updates off)
$P update --channel beta
journalctl -u epd-update -n 50
```

`status` also lists rejected releases. To retry one, remove it from
`rejected` in `/opt/e-pages/data/update-state.json`.

### Install, switch and roll back by hand

From a checkout (installs its committed `HEAD`):

```bash
cd ~/google-calendar-api && git pull
bash deploy/install-release.sh
```

From published files (the code and wheels tars of one release):

```bash
mkdir -p /tmp/rel && cd /tmp/rel
tar -xzf e-pages-0.2.0.tar.gz && tar -xf e-pages-0.2.0-wheels-cp313-linux_armv6l.tar
sudo env PYTHONPATH=/tmp/rel/src python3 -m gcal_epd.releases install \
    --source e-pages-0.2.0.tar.gz --wheels wheels --user "$USER"
```

The display keeps running the old release while the new one builds
(several minutes on a Pi Zero). Then:

```bash
$P list                 # installed releases, current and previous marked
$P rollback             # back to the previous release
$P switch 0.2.0         # any installed release
$P prune                # remove old and unfinished releases
```

`switch` and `rollback` also reinstall the systemd units from the release
they switch to, so the units always match the code. A switch takes effect
at the next refresh or boot.

A display that still runs from a git checkout moves to this layout once,
with `bash deploy/install-release.sh --migrate-from ~/google-calendar-api`.
A display installed before automatic updates existed gets them by
installing, once by hand, a release that has them.

---

## Rules and pitfalls

| Rule | Why |
|---|---|
| Never commit, print or log `ics_feeds.toml` or its URLs | each URL is a bearer token to a private calendar |
| Never copy the signing key or a device password anywhere | the key is what makes a release trusted |
| Wheels must be `linux_armv6l` or `any` | ARMv7 wheels crash a Pi Zero with "Illegal instruction"; the build refuses them |
| Build tars with Python's `tarfile`, not a Mac's `tar` | macOS adds extended attributes and `._` files |
| Do not pass `PYTHONPATH` to the release's own commands | the new release would import the installer's copy; `installer.child_env()` strips it |
| The app needs `LG_WD` pointing at `data/` | lgpio makes pipes in its working directory, and the release is read-only |
| `prepare.sh` only works on a card that never booted | cloud-init runs `user-data` once per card |
| `firstboot.sh` must not need the network | a new display has no Wi-Fi until its owner sets it |
