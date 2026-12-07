#!/usr/bin/env python3
"""Bump the pinned openSUSE Tumbleweed snapshot in pkgs/opensuse/sources.nix.

openSUSE's KMPs are built for one exact kernel release, so the kernel, every
KMP, systemd-boot and shim are pinned together, from ONE dated Tumbleweed
snapshot. This script finds the newest snapshot that is also kept under
/history (the pins fetch from there first), then runs pkgs/opensuse/update.py
to repin everything to it. update.py needs `rpm2cpio`, `cpio`, `zstd` and, when
NVIDIA is pinned, `nix` on PATH.

A snapshot that brings nothing new (same kernel, KMPs, systemd-boot, shim and
NVIDIA) is not pinned: the files are put back as they were. The same goes for a
snapshot update.py can't pin, typically because a KMP isn't rebuilt for the new
kernel yet: nothing is written and the reason is listed in opensuse-todo.md,
which the workflow turns into an issue. Never goes backwards.

The kernel-config is refreshed by update.py; kernel-modules.list is refreshed by
the workflow afterwards (`nix build .#opensuse-kernel.vendored`).

Writes bump-summary.md (the commit body) and, under GitHub Actions, the outputs
`changed`, `title` (a bump was written) and `todo`, `todo_title` (it needs a
person). Standard library only.
"""

from __future__ import annotations

import argparse
import datetime as dt
import os
import re
import subprocess
import sys
import urllib.error
from pathlib import Path

from pinlib import get_field, http_get, find_block

REPO = "https://download.opensuse.org"
LIVE = f"{REPO}/tumbleweed/repo/oss"
HISTORY = f"{REPO}/history/{{snapshot}}/tumbleweed/repo/oss"
HERE = Path(__file__).resolve().parent
UPDATE = HERE.parent / "pkgs" / "opensuse" / "update.py"
# How many days back to look for a snapshot /history already holds: the live
# repo can be a day or two ahead of it.
HISTORY_LAG_DAYS = 7


# ── finding the newest snapshot ─────────────────────────────────────────────

def _today() -> dt.date:
    return dt.datetime.now(dt.timezone.utc).date()


def _as_snapshot(day: dt.date) -> str:
    return day.strftime("%Y%m%d")


def _plausible(day: dt.date) -> bool:
    """A live snapshot is never in the future (bar a timezone) nor months old."""
    today = _today()
    return today - dt.timedelta(days=60) <= day <= today + dt.timedelta(days=1)


def _date_from_digits(digits: str) -> dt.date | None:
    """`digits` read as YYYYMMDD, or as a Unix timestamp when it is longer.

    The repository metadata's <revision> is not always a date: depending on the
    mirror it can be a Unix timestamp. Taking its first 8 digits blindly gives
    garbage (e.g. 17966330) that strptime then rejects.
    """
    day = None
    if len(digits) == 8:
        try:
            day = dt.datetime.strptime(digits, "%Y%m%d").date()
        except ValueError:
            pass
    elif 9 <= len(digits) <= 11:  # seconds since the epoch
        try:
            day = dt.datetime.fromtimestamp(int(digits), dt.timezone.utc).date()
        except (ValueError, OverflowError, OSError):
            pass
    return day if day is not None and _plausible(day) else None


def live_snapshot() -> str:
    """The snapshot the live Tumbleweed repo is at (YYYYMMDD).

    Tries the media file, then the repository metadata, and only trusts a value
    that is a real, recent date. If neither tells, falls back to today (UTC):
    latest_snapshot() walks back from it until /history holds the snapshot, so
    an upper bound is all it needs.
    """
    try:
        for line in http_get(f"{LIVE}/media.1/media").decode().splitlines():
            m = re.fullmatch(r"(?:openSUSE-)?(\d{8})(?:-\d+)?", line.strip())
            day = _date_from_digits(m.group(1)) if m else None
            if day:
                return _as_snapshot(day)
    except urllib.error.URLError:
        pass
    try:
        repomd = http_get(f"{LIVE}/repodata/repomd.xml").decode()
    except urllib.error.URLError:
        repomd = ""
    # <revision> is the snapshot as YYYYMMDD on some mirrors and a Unix
    # timestamp on others; the first <timestamp> is a Unix timestamp.
    for pattern in (r"<revision>\s*(\d+)\s*</revision>", r"<timestamp>\s*(\d+)\s*</timestamp>"):
        m = re.search(pattern, repomd)
        day = _date_from_digits(m.group(1)) if m else None
        if day:
            return _as_snapshot(day)
    today = _today()
    print(f"warning: could not read the live snapshot, starting from today ({today})", file=sys.stderr)
    return _as_snapshot(today)


def in_history(snapshot: str) -> bool:
    try:
        http_get(f"{HISTORY.format(snapshot=snapshot)}/repodata/repomd.xml")
        return True
    except urllib.error.HTTPError as e:
        if e.code in (403, 404):
            return False
        raise


def latest_snapshot() -> str:
    """Newest snapshot that /history holds, starting from the live one."""
    live = dt.datetime.strptime(live_snapshot(), "%Y%m%d").date()
    for back in range(HISTORY_LAG_DAYS + 1):
        s = (live - dt.timedelta(days=back)).strftime("%Y%m%d")
        if in_history(s):
            return s
    raise SystemExit(f"no snapshot of the last {HISTORY_LAG_DAYS} days is under /history")


# ── reading the pins ────────────────────────────────────────────────────────

_SNAPSHOT_LINE = re.compile(r'(?m)^  snapshot = "\d+";\n')


def without_snapshot(text: str) -> str:
    return _SNAPSHOT_LINE.sub("", text)


def pins(text: str) -> dict[str, str]:
    """What the summary reports: the versions behind a sources.nix."""
    out = {
        "kernel": get_field(text, ["kernel"], "modDirVersion"),
        "systemd-boot": get_field(text, ["systemd-boot"], "version"),
    }
    lo, hi = find_block(text, ["kmps"])
    for name in re.findall(r"(?m)^    ([\w-]+) = \{", text[lo:hi]):
        out[name] = get_field(text, ["kmps", name], "version")
    try:
        out["nvidia"] = get_field(text, ["nvidia"], "version")
    except KeyError:  # `nvidia = null;`
        pass
    return out


# ── running update.py ───────────────────────────────────────────────────────

def run_update(snapshot: str, no_nvidia: bool) -> subprocess.CompletedProcess:
    cmd = [sys.executable, str(UPDATE), snapshot] + (["--no-nvidia"] if no_nvidia else [])
    return subprocess.run(cmd, capture_output=True, text=True)


def emit(**kv: str) -> None:
    path = os.environ.get("GITHUB_OUTPUT")
    if not path:
        return
    with open(path, "a", encoding="utf-8") as f:
        for key, value in kv.items():
            f.write(f"{key}={value}\n")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--sources", default="pkgs/opensuse/sources.nix")
    ap.add_argument("--snapshot", help="pin this snapshot (YYYYMMDD) instead of the newest; may go backwards")
    ap.add_argument("--dry-run", action="store_true", help="report the newest snapshot only, write nothing")
    args = ap.parse_args()

    sources = Path(args.sources)
    config = sources.parent / "kernel-config"
    text = sources.read_text(encoding="utf-8")
    cur_snapshot = get_field(text, [], "snapshot")
    cur = pins(text)

    if args.snapshot:
        if not re.fullmatch(r"\d{8}", args.snapshot):
            raise SystemExit("--snapshot must look like 20261130")
        snapshot = args.snapshot
    else:
        snapshot = latest_snapshot()
        if snapshot <= cur_snapshot:  # YYYYMMDD sorts like a date
            print(f"opensuse pin is current: snapshot {cur_snapshot} (newest under /history: {snapshot})")
            emit(changed="false", todo="false")
            return 0

    print(f"snapshot {cur_snapshot} -> {snapshot}")
    if args.dry_run:
        emit(changed="false", todo="false")
        return 0

    old_config = config.read_bytes() if config.exists() else None

    def restore() -> None:
        sources.write_text(text, encoding="utf-8")
        if old_config is not None:
            config.write_bytes(old_config)

    # NVIDIA stays unpinned if it is unpinned now (update.py would hash NVIDIA's userspace otherwise).
    done = run_update(snapshot, no_nvidia="nvidia" not in cur)
    sys.stdout.write(done.stdout)
    sys.stderr.write(done.stderr)

    if done.returncode != 0:
        restore()
        reason = (done.stderr.strip().splitlines() or ["update.py failed"])[-1]
        Path("opensuse-todo.md").write_text(
            f"The newest Tumbleweed snapshot, `{snapshot}`, could not be pinned automatically "
            f"(the pin is still `{cur_snapshot}`):\n\n> {reason}\n\n"
            "Most often a KMP (bcachefs, v4l2loopback, NVIDIA) is not rebuilt for the new kernel yet: "
            "the next scheduled run tries a later snapshot. If it persists, pin one by hand, see "
            "`pkgs/opensuse/update.py`.\n",
            encoding="utf-8",
        )
        emit(changed="false", todo="true", todo_title=f"opensuse: manual bump needed (snapshot {snapshot})")
        print(f"todo: {reason}", file=sys.stderr)
        return 0

    new_text = sources.read_text(encoding="utf-8")
    if without_snapshot(new_text) == without_snapshot(text):
        restore()
        print(f"snapshot {snapshot} holds the same packages as {cur_snapshot}: nothing to pin")
        emit(changed="false", todo="false")
        return 0

    new = pins(new_text)
    rows = ["| Package | From | To |", "|---|---|---|", f"| snapshot | `{cur_snapshot}` | `{snapshot}` |"]
    for name in dict.fromkeys([*cur, *new]):
        rows.append(f"| {name} | `{cur.get(name, '-')}` | `{new.get(name, '-')}` |")
    body = [
        "Bump the pinned openSUSE Tumbleweed artifacts (kernel, KMPs, systemd-boot and shim move together).",
        "",
        *rows,
        "",
        "Hashes come from the snapshot's repository metadata; `pkgs/opensuse/kernel-config` and `kernel-modules.list` are refreshed by the workflow.",
        "**Read the diff**: these pins decide which signed boot chain the EAC entry runs.",
    ]
    Path("bump-summary.md").write_text("\n".join(body) + "\n", encoding="utf-8")

    emit(
        changed="true",
        todo="false",
        title=f"opensuse: kernel {new['kernel']} (snapshot {snapshot})",
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
