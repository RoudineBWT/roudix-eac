# Keeping the pins current

The EAC path runs a vendor's signed kernel and systemd-boot, pinned by hash in
`pkgs/<vendor>/sources.nix`. Five workflows keep those pins from going stale.
None of them pushes to a binary cache: the artifacts are fetched from their
vendors (download.opensuse.org, mirror.cachyos.org) every time.

| Workflow | When | What it does |
|---|---|---|
| `check-pins.yml` | Mon, Wed, Fri, on PRs touching `pkgs/` or `scripts/` | Runs the script tests, then builds every pinned artifact (`nix build .#opensuse-kernel …`, the kernels, modules and boot chains of both vendors) so a pin that can't be fetched any more fails here. On the weekly run a failure opens (or comments on) an issue labelled `pins`. |
| `bump-opensuse.yml` | Mon, Wed, Fri, or by hand (optionally with a `snapshot` input) | `scripts/bump_opensuse.py` finds the newest Tumbleweed snapshot that is also kept under `/history` and runs `pkgs/opensuse/update.py` to repin the kernel, the KMPs, systemd-boot and shim to it, all from that one snapshot (a KMP is built for one exact kernel). A snapshot with the same packages as the pin is not pinned. The workflow then refreshes `kernel-config` and `kernel-modules.list` (`nix build .#opensuse-kernel.vendored`), builds the kernel, its KMPs and the boot chain, runs the openSUSE VM checks (`kernel-vm-opensuse`, `secure-boot-vm-opensuse`) and commits to the default branch (with a failure note in the commit and an issue if the build or the checks failed). A snapshot it can't pin on its own becomes an issue (label `bump`). |
| `bump-cachyos.yml` | Mon, Wed, Fri, or by hand | `scripts/bump_cachyos.py` reads CachyOS's package database (`cachyos.db`) and, when `linux-cachyos-eac` is newer than the pin, repins the kernel, its headers, the NVIDIA, ZFS and r8125 packages, systemd-boot and the signing key, all at one version (a module is signed for one exact kernel build). It also reads the kernel's `.config` out of the headers package, kernel.org's hash of the vanilla source and NVIDIA's driver versions (from the packages' dependencies). The workflow then refreshes `kernel-modules.list` (`nix build .#cachyos-kernel.vendored`), builds the kernel, its modules and the boot chain, runs the CachyOS VM checks (`kernel-vm-cachyos`, `secure-boot-vm-cachyos`) and commits to the default branch (with a failure note in the commit and an issue if the build or the checks failed). A database caught half-way through an update (mixed versions) or a missing package becomes an issue (label `bump`). |
| `update-flake-lock.yml` | Mon, Wed, Fri (after the bumps and the pin check), or by hand | `nix flake update`, then `nix flake check`. `flake.lock` is committed to the default branch either way; if the checks failed, the commit says so and an issue is opened. Nothing is done when the lock didn't change. |

## Why CachyOS has an issue fallback

CachyOS is a rolling repo: its database can be caught while the kernel is
already new and a module package (NVIDIA, ZFS, r8125) is not yet. Pinning that
mix would give modules signed for another kernel build, so the script writes
nothing and the reason goes into an issue; the next scheduled run tries again.
Old package files also disappear from the mirror, which is why the bump has to
keep up and `check-pins.yml` fetches every pin on its Mon/Wed/Fri run.

## Why openSUSE has an issue fallback

Tumbleweed rolls fast, and a KMP (bcachefs, v4l2loopback, NVIDIA's open modules)
is only useful once openSUSE rebuilt it for the new kernel. When the newest
snapshot has a kernel but not yet its KMPs, `update.py` finds no match and the
script writes nothing for it: the reason goes into an issue, and the next scheduled
run tries a later snapshot. To pin one yourself, run the workflow by hand with
the `snapshot` input, or see "Running the scripts by hand".

## Setup

1. If the default branch is protected, allow `github-actions[bot]` to push to it:
   the bump workflows commit directly to it.
2. Run each workflow once from the Actions tab (*Run workflow*) to check it works
   on your repository. Labels (`pins`, `bump`) are created on first use.
3. Pushes and pull requests made with the default token do not trigger other
   workflows. That's why the bump and update workflows run `nix flake check` themselves.

## Running the scripts by hand

```bash
python3 scripts/bump_opensuse.py --dry-run   # report only: the newest snapshot under /history
nix shell nixpkgs#python3 nixpkgs#rpm nixpkgs#cpio nixpkgs#zstd -c \
  python3 scripts/bump_opensuse.py [--snapshot YYYYMMDD]   # rewrites pkgs/opensuse/{sources.nix,kernel-config}
python3 scripts/bump_cachyos.py --dry-run    # report only: the newest linux-cachyos-eac
nix shell nixpkgs#python3 nixpkgs#zstd nixpkgs#gnutar -c \
  python3 scripts/bump_cachyos.py            # rewrites pkgs/cachyos/{sources.nix,kernel-config}
python3 -m unittest discover -s scripts -v   # offline tests (network mocked)
```

`bump_opensuse.py` pins a snapshot only if it is newer than the pin (an explicit
`--snapshot` may go backwards), and puts the files back when the snapshot brings
no new package or can't be pinned. `bump_cachyos.py` never goes backwards (a
stale mirror can't downgrade a pin) and refuses a database whose kernel and
module packages are at different versions.

## Limits

- The parsing and rewriting of the pinned files and the scripts' decision logic
  are covered by offline tests. The calls to download.opensuse.org,
  mirror.cachyos.org and cdn.kernel.org are not: they depend on those services' page and API formats,
  so the first runs should be watched.
- A bump lands on the default branch without review, **even when `nix flake
  check` (or the kernel build) failed** (the commit message and an issue say so). It changes which
  signed boot chain the EAC entry runs: read the commit, and boot the new entry
  (`eacnix-check`) before relying on it. After a failed check, fix or revert
  the commit.
- `check-pins.yml` can only tell that a pin is *gone*, not that it is *outdated*;
  the bump workflows cover that.
