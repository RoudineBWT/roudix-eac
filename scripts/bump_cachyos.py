#!/usr/bin/env python3
"""Bump the pinned CachyOS EAC artifacts in pkgs/cachyos/sources.nix.

CachyOS is a rolling repo with one package database (`cachyos.db`). The EAC
kernel, its headers, every module package (NVIDIA, ZFS, r8125), the signed
systemd-boot and the signing key are read from it: version, file name and
SHA-256 (no package is downloaded for the pins). The kernel and all its module
packages must be at the same version, because a module is signed for one exact
kernel build; if the database is caught half-way through an update, nothing is
written and the reason goes to cachyos-todo.md.

It also refreshes pkgs/cachyos/kernel-config from the headers package (the
only place with the kernel's .config), the kernel.org hash of the vanilla
source (for kernelPackages tools) and the NVIDIA driver versions (read from the
module packages' dependencies, which pick NVIDIA's userspace out of nixpkgs).
kernel-modules.list is refreshed by the workflow afterwards
(`nix build .#cachyos-kernel.vendored`).

Each pin is followed on its own: systemd-boot and the signing key move even
when the kernel doesn't, because CachyOS drops their old files too. A rebuild
under the same version (new hash) is repinned. Never goes backwards.

Writes bump-summary.md (the commit body) and, under GitHub Actions, the outputs
`changed`, `title` (a bump was written) and `todo`, `todo_title` (it needs a
person). Needs `zstd` on PATH (for the database and the packages). Standard
library only otherwise.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import os
import re
import subprocess
import sys
import tarfile
from pathlib import Path

from pinlib import find_block, get_field, hex_to_sri, http_get, set_field

REPO = "https://mirror.cachyos.org/repo/x86_64/cachyos"
DB_URL = f"{REPO}/cachyos.db"
KERNEL = "linux-cachyos-eac"
KMODS = {"r8125": f"{KERNEL}-r8125", "zfs": f"{KERNEL}-zfs"}
NVIDIA = {"open": f"{KERNEL}-nvidia-open", "proprietary": f"{KERNEL}-nvidia-580xx"}
BOOT = "systemd-boot-cachyos-signed"
KEY = "cachyos-eac-signing-key"
# Packages that must share the kernel's version.
FAMILY = [KERNEL, f"{KERNEL}-headers", *KMODS.values(), *NVIDIA.values()]


# ── the package database ────────────────────────────────────────────────────

def parse_desc(text: str) -> dict[str, list[str]]:
    """An Arch `desc` file: `%FIELD%` lines, each followed by its values and a blank line."""
    fields: dict[str, list[str]] = {}
    key = None
    for line in text.splitlines():
        if line.startswith("%") and line.endswith("%"):
            key = line.strip("%")
            fields[key] = []
        elif not line:
            key = None
        elif key is not None:
            fields[key].append(line)
    return fields


def read_packages(db: bytes) -> dict[str, dict]:
    """name -> {version, filename, sha256, depends, provides}, from the repo database."""
    try:
        tar = tarfile.open(fileobj=io.BytesIO(db), mode="r:*")
    except tarfile.ReadError:  # zstd: not in the standard library everywhere
        raw = subprocess.run(["zstd", "-dc"], input=db, capture_output=True, check=True).stdout
        tar = tarfile.open(fileobj=io.BytesIO(raw), mode="r:*")
    packages: dict[str, dict] = {}
    with tar:
        for member in tar.getmembers():
            if not member.name.endswith("/desc"):
                continue
            f = tar.extractfile(member)
            if f is None:
                continue
            fields = parse_desc(f.read().decode())
            packages[fields["NAME"][0]] = {
                "version": fields["VERSION"][0],
                "filename": fields["FILENAME"][0],
                "sha256": fields["SHA256SUM"][0],
                "depends": fields.get("DEPENDS", []),
                "provides": fields.get("PROVIDES", []),
            }
    return packages


def nvidia_driver_version(info: dict) -> str | None:
    """NVIDIA's driver version, from the `nvidia-utils=<version>` dependency or provide."""
    for entry in [*info["depends"], *info["provides"]]:
        m = re.match(r"nvidia(?:-\d+xx)?-utils[=>]=?(\d[\d.]*)", entry)
        if m:
            return m.group(1)
    return None


def split_version(v: str) -> tuple[str, str]:
    """`7.3.5-2` -> (`7.3.5`, `2`); an epoch (`1:`) is dropped."""
    v = v.split(":", 1)[-1]
    base, _, rel = v.rpartition("-")
    return base, rel


def newer(a: str, b: str) -> bool:
    """Whether package version `a` is newer than `b`."""
    def key(v: str) -> list[tuple[int, ...]]:
        # "262.2_1-1" -> [(262, 2, 1), (1,)]; int() alone would read "2_1" as 21.
        return [tuple(map(int, re.findall(r"\d+", part))) for part in split_version(v)]

    return key(a) > key(b)


# ── network pieces, split out for the tests ─────────────────────────────────

def fetch_db() -> bytes:
    return http_get(DB_URL)


def fetch_config(url: str, sha256: str, member: str) -> bytes:
    """The kernel's .config out of the headers package (checked against the database's hash)."""
    data = http_get(url)
    if hashlib.sha256(data).hexdigest() != sha256:
        raise RuntimeError(f"{url} does not match the hash in the package database")
    return subprocess.run(
        ["tar", "-I", "zstd", "-xO", "-f", "-", member], input=data, capture_output=True, check=True
    ).stdout


def kernel_tarball_sri(version: str) -> str | None:
    """kernel.org's hash of linux-<version>.tar.xz, from sha256sums.asc; None if not listed."""
    major = version.split(".")[0]
    text = http_get(f"https://cdn.kernel.org/pub/linux/kernel/v{major}.x/sha256sums.asc").decode()
    for line in text.splitlines():
        m = re.fullmatch(rf"([0-9a-f]{{64}})\s+linux-{re.escape(version)}\.tar\.xz", line.strip())
        if m:
            return hex_to_sri(m.group(1))
    return None


# ── rewriting sources.nix ───────────────────────────────────────────────────

def pkg_url(info: dict) -> str:
    return "${repo}/" + info["filename"]


def set_driver_version(text: str, flavor: str, version: str | None) -> str:
    lo, hi = find_block(text, ["nvidia", flavor])
    new = f'"{version}"' if version else "null"
    seg = re.sub(r'driverVersion = (?:null|"[^"]*");', f"driverVersion = {new};", text[lo:hi])
    return text[:lo] + seg + text[hi:]


def pin(text: str, path: list[str], info: dict, with_version: bool = True) -> str:
    if with_version:
        text = set_field(text, path, "version", info["version"])
    text = set_field(text, path, "url", pkg_url(info))
    return set_field(text, path, "hash", hex_to_sri(info["sha256"]))


def rewrite_kernel(text: str, pk: dict[str, dict], upstream_sri: str | None) -> str:
    """The kernel, its headers and modules: always moved together."""
    kernel = pk[KERNEL]
    pkgver = kernel["version"]
    base, _ = split_version(pkgver)

    text = set_field(text, [], "release", f"cachyos-eac-{pkgver}")
    text = set_field(text, ["kernel"], "version", base)
    text = set_field(text, ["kernel"], "pkgver", pkgver)
    text = set_field(text, ["kernel"], "modDirVersion", f"{pkgver}-cachyos-eac")
    text = set_field(
        text, ["kernel", "upstream"], "url",
        f"https://cdn.kernel.org/pub/linux/kernel/v{base.split('.')[0]}.x/linux-{base}.tar.xz",
    )
    if upstream_sri:
        text = set_field(text, ["kernel", "upstream"], "hash", upstream_sri)
    text = pin(text, ["kernel", "pkg"], kernel, with_version=False)
    text = pin(text, ["kernel", "headers"], pk[f"{KERNEL}-headers"], with_version=False)
    for name, pkg in KMODS.items():
        text = pin(text, ["kmods", name], pk[pkg])
    for flavor, pkg in NVIDIA.items():
        text = pin(text, ["nvidia", flavor], pk[pkg])
        text = set_driver_version(text, flavor, nvidia_driver_version(pk[pkg]))
    return text


def stale(text: str, path: list[str], info: dict, cur: str) -> bool:
    """Whether the pin at `path` (at version `cur`) has to follow the database's `info`."""
    if newer(info["version"], cur):
        return True
    if newer(cur, info["version"]):
        return False
    return (get_field(text, path, "url"), get_field(text, path, "hash")) != (pkg_url(info), hex_to_sri(info["sha256"]))


def kernel_stale(text: str, pk: dict[str, dict]) -> bool:
    cur = get_field(text, ["kernel"], "pkgver")
    paths = {
        KERNEL: ["kernel", "pkg"],
        f"{KERNEL}-headers": ["kernel", "headers"],
        **{pkg: ["kmods", name] for name, pkg in KMODS.items()},
        **{pkg: ["nvidia", flavor] for flavor, pkg in NVIDIA.items()},
    }
    return any(stale(text, path, pk[name], cur) for name, path in paths.items())


def pins(text: str) -> dict[str, str]:
    """name -> version, for the summary table."""
    out = {"kernel": get_field(text, ["kernel"], "pkgver")}
    out["systemd-boot"] = get_field(text, ["systemd-boot"], "version")
    out["signing-key"] = get_field(text, ["signing-key"], "version")
    for flavor in NVIDIA:
        lo, hi = find_block(text, ["nvidia", flavor])
        m = re.search(r'driverVersion = "([^"]*)";', text[lo:hi])
        out[f"nvidia ({flavor})"] = m.group(1) if m else "unknown"
    return out


def emit(**kv: str) -> None:
    path = os.environ.get("GITHUB_OUTPUT")
    if not path:
        return
    with open(path, "a", encoding="utf-8") as f:
        for key, value in kv.items():
            f.write(f"{key}={value}\n")


def todo(problems: list[str], title: str) -> None:
    listing = "".join(f"> {p}\n" for p in problems)
    Path("cachyos-todo.md").write_text(
        f"Some CachyOS EAC pins could not be bumped automatically:\n\n{listing}\n"
        "The next scheduled run tries again. If it persists, repin by hand: "
        "`python3 scripts/bump_cachyos.py`, then "
        "`nix build .#cachyos-kernel.vendored && cp -L --no-preserve=mode result/* pkgs/cachyos/`.\n",
        encoding="utf-8",
    )
    emit(todo="true", todo_title=title)
    for p in problems:
        print(f"todo: {p}", file=sys.stderr)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--sources", default="pkgs/cachyos/sources.nix")
    ap.add_argument("--dry-run", action="store_true", help="report what would move, write nothing")
    args = ap.parse_args()

    sources = Path(args.sources)
    config = sources.parent / "kernel-config"
    modules_list = sources.parent / "kernel-modules.list"
    text = sources.read_text(encoding="utf-8")
    cur = get_field(text, ["kernel"], "pkgver")

    pk = read_packages(fetch_db())
    new_text = text
    kconfig = None
    problems: list[str] = []
    title = "cachyos: manual bump needed"

    # systemd-boot and the signing key don't depend on the kernel, so a kernel
    # update that is stuck must not hold them back.
    for path, name in ((["systemd-boot"], BOOT), (["signing-key"], KEY)):
        if name not in pk:
            problems.append(f"the package database has no {name}")
            title = "cachyos: manual bump needed (packages missing)"
        elif stale(new_text, path, pk[name], get_field(new_text, path, "version")):
            new_text = pin(new_text, path, pk[name])

    missing = [n for n in FAMILY if n not in pk]
    versions = {n: pk[n]["version"] for n in FAMILY if n in pk}
    if missing:
        problems.append(f"the package database has no {', '.join(missing)}")
        title = "cachyos: manual bump needed (packages missing)"
    elif len(set(versions.values())) != 1:
        listing = ", ".join(f"{n} {v}" for n, v in versions.items())
        problems.append(f"the kernel and its module packages are at different versions (an update is in progress?): {listing}")
        title = "cachyos: manual bump needed (mixed versions)"
    elif kernel_stale(text, pk):
        new = versions[KERNEL]
        base, _ = split_version(new)
        member = f"usr/lib/modules/{new}-cachyos-eac/build/.config"
        headers = pk[f"{KERNEL}-headers"]
        try:
            if not args.dry_run:
                kconfig = fetch_config(f"{REPO}/{headers['filename']}", headers["sha256"], member)
        except (subprocess.CalledProcessError, RuntimeError) as e:
            problems.append(f"could not read {member} from the headers package: {e}")
            title = f"cachyos: manual bump needed ({new})"
        else:
            upstream_sri = None if args.dry_run else kernel_tarball_sri(base)
            if upstream_sri is None and not args.dry_run:
                print(f"warning: kernel.org has no linux-{base}.tar.xz hash; the upstream hash is left as it was", file=sys.stderr)
            new_text = rewrite_kernel(new_text, pk, upstream_sri)

    emit(todo="false")
    if problems:
        todo(problems, title)

    if new_text == text:
        print(f"cachyos pins: nothing to write (kernel {cur})")
        emit(changed="false")
        return 0

    before, after = pins(text), pins(new_text)
    moved = [n for n in after if before[n] != after[n]]
    what = ", ".join(f"{n} {after[n]}" for n in moved) or "rebuilt packages"
    print(f"cachyos: {what}")
    if args.dry_run:
        emit(changed="false")
        return 0

    sources.write_text(new_text, encoding="utf-8")
    if kconfig is not None:
        config.write_bytes(kconfig)
    if not modules_list.exists():
        modules_list.write_text("", encoding="utf-8")  # the workflow regenerates it

    rows = ["| Package | From | To |", "|---|---|---|"]
    for name in after:
        rows.append(f"| {name} | `{before[name]}` | `{after[name]}` |")
    body = [
        "Bump the pinned CachyOS EAC artifacts.",
        "",
        *rows,
        "",
        "Hashes come from CachyOS's package database; `pkgs/cachyos/kernel-config` comes from the headers package"
        " and `kernel-modules.list` is refreshed by the workflow.",
        "**Read the diff**: these pins decide which signed boot chain the EAC entry runs.",
    ]
    Path("bump-summary.md").write_text("\n".join(body) + "\n", encoding="utf-8")
    title = f"cachyos: linux-cachyos-eac {after['kernel']}" if "kernel" in moved else f"cachyos: {what}"
    emit(changed="true", title=title)
    return 0


if __name__ == "__main__":
    sys.exit(main())
