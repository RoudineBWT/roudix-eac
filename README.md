# roudix-eac

A NixOS module that adds a boot target running a **vendor-signed kernel**, to
meet the boot requirements of Easy Anti-Cheat's Linux v2 (Secure Boot, TPM 2.0
measured boot, a kernel and modules signed with well-known keys).

This repository is a fork of [samos667/eacnix](https://github.com/samos667/eacnix),
and all the credit for the original design and work goes to them: go see their
README. This fork keeps the module (`eacnix`), keeps only two vendors
(openSUSE and CachyOS) and adds automation around the pins.

> **Heads up:** the EAC path boots a binary kernel from another distribution,
> pinned by hash. Nothing here is endorsed by Epic, and whether EAC accepts any
> given setup is not guaranteed. Read [docs/findings.md](docs/findings.md) for
> what was actually measured, and what is still unknown.

## How it works

Epic's published rules ask for a kernel and modules signed by a well-known
organisation. NixOS kernels are built locally and unsigned, so `eacnix` takes
the signed kernel from a vendor instead of building one:

- the vendor's **kernel and modules** are unpacked from its RPMs or packages, byte for byte
  (nothing is rebuilt or re-signed, the build even checks the signatures);
- the vendor's **signed systemd-boot** is copied to the ESP as it is, and the
  firmware starts it directly (no shim, no MOK);
- the NixOS system is applied on top of it (`lockdown=integrity`, kexec off,
  IOMMU, no unsigned modules, …) either as an `eac` specialisation next to your
  normal system, or as the whole system.

Your normal boot entry is left as it is.

## Vendors

| `eacnix.vendor` | Kernel | Boot chain | Needs enrolling | NVIDIA |
|---|---|---|---|---|
| `opensuse` (default) | openSUSE Tumbleweed | openSUSE's signed systemd-boot, started by the firmware (no shim, no MOK) | openSUSE's Secure Boot CA in the firmware's `db` | open modules, signed by openSUSE (when pinned) |
| `cachyos` | CachyOS `linux-cachyos-eac` | CachyOS's signed systemd-boot, started by the firmware (no shim, no MOK) | the CachyOS EAC CA in the firmware's `db` | open (`nvidia-open`) or proprietary (`nvidia-580xx`, Maxwell to Volta), signed by CachyOS (when pinned) |

Pins live in `pkgs/<vendor>/sources.nix`. With openSUSE, the kernel, every KMP
(signed out-of-tree modules such as `bcachefs` and `v4l2loopback`), systemd-boot
and shim come from **one** dated Tumbleweed snapshot, because a KMP is built for
one exact kernel. With CachyOS, the kernel, its headers, the NVIDIA, ZFS and
r8125 packages, systemd-boot and the signing key come from CachyOS's rolling
package database, all at the same version.

**Epic's list.** openSUSE's key is on Epic's list of well-known keys. CachyOS
says Epic accepts its EAC key; that comes from CachyOS, not from anything this
repository can check: read Epic's list yourself before relying on `cachyos`.

**Coming from Fedora or Bazzite.** Those vendors were removed. Switching the
vendor makes `eacnix-boot` delete the old shim and grub files from
`<ESP>/EFI/eacnix`; a Universal Blue MOK enrolled earlier stays in the firmware
until you remove it (`mokutil --delete`), and `eacnix-check` fails on it.

## Usage

Add the flake and enable the module:

```nix
{
  inputs.roudix-eac.url = "github:RoudineBWT/roudix-eac";

  outputs = { nixpkgs, roudix-eac, ... }: {
    nixosConfigurations.myhost = nixpkgs.lib.nixosSystem {
      modules = [
        roudix-eac.nixosModules.default
        {
          eacnix.enable = true;
          eacnix.vendor = "opensuse"; # or "cachyos"

          # Signed out-of-tree modules, no MOK needed
          eacnix.opensuse.kmps = [ "v4l2loopback" ]; # openSUSE
          # eacnix.cachyos.kmps = [ "r8125" ];       # CachyOS

          # NVIDIA from a vendor's signed modules
          # eacnix.nvidia.enable = true;
        }
      ];
    };
  };
}
```

The main options (all described in [`modules/eacnix.nix`](modules/eacnix.nix)):

| Option | Default | What it does |
|---|---|---|
| `eacnix.enable` | `false` | Adds the EAC boot target. |
| `eacnix.vendor` | `"opensuse"` | Whose signed kernel to boot: `opensuse` or `cachyos`. |
| `eacnix.mode` | `"specialisation"` | `specialisation`: an `eac` entry next to your system. `system`: the whole system runs the vendor's kernel. |
| `eacnix.nvidia.enable` / `.flavor` | `false` / `"open"` | NVIDIA's driver from a vendor's signed modules. |
| `eacnix.opensuse.kmps` | `[ ]` | openSUSE's signed KMPs to load. |
| `eacnix.cachyos.kmps` | `[ ]` | CachyOS's signed modules to load (`r8125`, `zfs`). |
| `eacnix.boot.*` | | ESP directory, generations kept, firmware entry label, … |

### First boot

1. Put the firmware in Setup Mode and enrol the vendor's CA (openSUSE's or
   CachyOS's), exposed as `system.build.eacnix.dbCerts`. With sbctl, copy it to
   `<pkiBundle>/keys/custom/db/` and run `sbctl enroll-keys -m -f --custom`.
   The vendor's systemd-boot and kernel are signed by that CA and must never be
   re-signed.
2. First run on CachyOS: `python3 scripts/bump_cachyos.py`, then
   `nix build .#cachyos-kernel.vendored && cp -L --no-preserve=mode result/* pkgs/cachyos/`
   (the vendored kernel config and module list are generated, not shipped).
3. Reboot into the EAC entry with `eac-reboot` (it sets `BootNext` once), or pick
   the firmware entry.
4. Check the result with `eacnix-check`: it tests the running boot against EAC
   Linux v2's published requirements and prints one line per requirement.

## Repository layout

```
modules/eacnix.nix     the NixOS module and its options
pkgs/
  opensuse/            Tumbleweed kernel, KMPs, systemd-boot, shim (update.py repins them)
  cachyos/             linux-cachyos-eac, its modules, systemd-boot, signing key (bump_cachyos.py repins them)
  eacnix-boot/         installs and selects the vendor boot path on the ESP
scripts/               the pin automation (standard library only) and its tests
tests/                 NixOS VM tests (kernel boot, Secure Boot + TPM, lanzaboote, full ESP)
docs/
  automation.md        how the pins are kept current
  findings.md          what the artifacts contain and what the TPM measured
```

## Keeping the pins current

A signed boot chain only helps while its pins can still be fetched, and old
vendor builds disappear (Tumbleweed rotates snapshots, CachyOS's mirror drops old files).
GitHub Actions keeps them fresh; see [docs/automation.md](docs/automation.md).

| Workflow | What it does |
|---|---|
| `bump-opensuse.yml` | Mon, Wed, Fri: newest Tumbleweed snapshot, repinned as a whole, then the kernel, KMPs and boot chain are built and the openSUSE VM checks run. |
| `bump-cachyos.yml` | Mon, Wed, Fri: newest `linux-cachyos-eac` from CachyOS's package database, repinned as a whole, then the kernel, modules and boot chain are built and the CachyOS VM checks run. |
| `update-flake-lock.yml` | Mon, Wed, Fri, after the bumps: `nix flake update` and the flake checks. |
| `check-pins.yml` | Mon, Wed, Fri and on PRs touching `pkgs/` or `scripts/`: the script tests, then every pinned artifact is fetched and unpacked. |
| `build-kernels.yml` | On pushes and PRs touching the flake or `pkgs/`: builds every kernel. |

The bump workflows commit straight to the default branch, and say in the commit
(and in an issue) when the build or the checks failed. **A bump changes which
signed boot chain the EAC entry runs**: read the commit, and boot the new entry
and run `eacnix-check` before relying on it.

### To bump a vendor by hand

```bash
# CachyOS
nix shell nixpkgs#python3 nixpkgs#zstd nixpkgs#gnutar -c python3 scripts/bump_cachyos.py
nix build .#cachyos-kernel.vendored && cp -L --no-preserve=mode result/* pkgs/cachyos/

# openSUSE (YYYYMMDD optional: defaults to the newest snapshot under /history)
nix shell nixpkgs#python3 nixpkgs#rpm nixpkgs#cpio nixpkgs#zstd -c \
  python3 scripts/bump_opensuse.py [--snapshot YYYYMMDD]
nix build .#opensuse-kernel.vendored && cp -L --no-preserve=mode result/* pkgs/opensuse/
```

Then run `nix flake check` (the VM tests need KVM) before committing.

## Development

```bash
python3 -m unittest discover -s scripts -v   # offline tests of the pin scripts (network mocked)
nix build .#opensuse-kernel                  # build one kernel (also: cachyos-kernel)
nix build .#checks.x86_64-linux.kernel-vm-opensuse
nix build .#checks.x86_64-linux.kernel-vm-cachyos
nix fmt                                      # nixfmt
```

## Credits

- [samos667/eacnix](https://github.com/samos667/eacnix): the original project
  this is forked from.
- The vendors whose signed kernels it boots: openSUSE and CachyOS.
- [xddxdd/nix-cachyos-kernel](https://github.com/xddxdd/nix-cachyos-kernel):
  its `eac/` packaging of CachyOS's EAC kernel was the model for the `cachyos`
  vendor, and its `version.json` gave the first pins.
