# roudix-eac

A NixOS module that adds a boot target running a **vendor-signed kernel**, to
meet the boot requirements of Easy Anti-Cheat's Linux v2 (Secure Boot, TPM 2.0
measured boot, a kernel and modules signed with well-known keys).

This repository is a fork of [samos667/eacnix](https://github.com/samos667/eacnix),
and all the credit for the original design and work goes to them: go see their
README. This fork keeps the module (`eacnix`) and adds more vendors and
automation around the pins.

> **Heads up:** the EAC path boots a binary kernel from another distribution,
> pinned by hash. Nothing here is endorsed by Epic, and whether EAC accepts any
> given setup is not guaranteed. Read [docs/findings.md](docs/findings.md) for
> what was actually measured, and what is still unknown.

## How it works

Epic's published rules ask for a kernel and modules signed by a well-known
organisation. NixOS kernels are built locally and unsigned, so `eacnix` takes
the signed kernel from a vendor instead of building one:

- the vendor's **kernel and modules** are unpacked from its RPMs, byte for byte
  (nothing is rebuilt or re-signed, the build even checks the signatures);
- the vendor's **boot chain** (shim + grub, or systemd-boot) is copied to the
  ESP as it is;
- the NixOS system is applied on top of it (`lockdown=integrity`, kexec off,
  IOMMU, no unsigned modules, …) either as an `eac` specialisation next to your
  normal system, or as the whole system.

Your normal boot entry is left as it is.

## Vendors

| `eacnix.vendor` | Kernel | Boot chain | Needs enrolling | NVIDIA |
|---|---|---|---|---|
| `fedora` (default) | Fedora 45 | Fedora's shim + grub (signed by both Microsoft UEFI CAs) | nothing | no |
| `bazzite` | Open Gaming Collective kernel (`ogc`, or `ogc-lts`), re-signed by Universal Blue | Fedora's shim + grub | Universal Blue's key as a MOK (`eacnix-enroll-mok`) | open modules, or proprietary (LTS kernel) |
| `opensuse` | openSUSE Tumbleweed | openSUSE's signed systemd-boot, started by the firmware (no shim, no MOK) | openSUSE's Secure Boot CA in the firmware's `db` | open modules, signed by openSUSE (when pinned) |

Pins live in `pkgs/<vendor>/sources.nix`. With openSUSE, the kernel, every KMP
(signed out-of-tree modules such as `bcachefs` and `v4l2loopback`), systemd-boot
and shim come from **one** dated Tumbleweed snapshot, because a KMP is built for
one exact kernel.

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
          eacnix.vendor = "opensuse"; # or "fedora" / "bazzite"

          # openSUSE: signed out-of-tree modules, no MOK needed
          eacnix.opensuse.kmps = [ "v4l2loopback" ];

          # NVIDIA from a vendor's signed modules (bazzite or opensuse)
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
| `eacnix.vendor` | `"fedora"` | Whose signed kernel to boot. |
| `eacnix.mode` | `"specialisation"` | `specialisation`: an `eac` entry next to your system. `system`: the whole system runs the vendor's kernel. |
| `eacnix.nvidia.enable` / `.flavor` | `false` / `"open"` | NVIDIA's driver from a vendor's signed modules. |
| `eacnix.opensuse.kmps` | `[ ]` | openSUSE's signed KMPs to load. |
| `eacnix.bazzite.kernel` | `"ogc"` | Bazzite's `ogc` or `ogc-lts` kernel. |
| `eacnix.boot.*` | | ESP directory, generations kept, grub timeout, firmware entry label, … |

### First boot

1. **Bazzite:** run `eacnix-enroll-mok`, then `eac-reboot`, and confirm in
   shim's MokManager.
2. **openSUSE:** put the firmware in Setup Mode and enrol openSUSE's CA, exposed
   as `system.build.eacnix.dbCerts`. With sbctl, copy it to
   `<pkiBundle>/keys/custom/db/` and run `sbctl enroll-keys -m -f --custom`.
3. Reboot into the EAC entry with `eac-reboot` (it sets `BootNext` once), or pick
   the firmware entry.
4. Check the result with `eacnix-check`: it tests the running boot against EAC
   Linux v2's published requirements and prints one line per requirement.

## Repository layout

```
modules/eacnix.nix     the NixOS module and its options
pkgs/
  fedora/              Fedora kernel, shim and grub pins
  bazzite/             Bazzite ogc / ogc-lts kernels and NVIDIA pins
  opensuse/            Tumbleweed kernel, KMPs, systemd-boot, shim (update.py repins them)
  eacnix-boot/         installs and selects the vendor boot path on the ESP
  eacnix-check/        checks the running boot against EAC's requirements
scripts/               the pin automation (standard library only) and its tests
tests/                 NixOS VM tests (kernel boot, Secure Boot + TPM, lanzaboote, full ESP)
docs/
  automation.md        how the pins are kept current
  findings.md          what the artifacts contain and what the TPM measured
```

## Keeping the pins current

A signed boot chain only helps while its pins can still be fetched, and old
vendor builds disappear (ghcr.io prunes tags, Tumbleweed rotates snapshots).
GitHub Actions keeps them fresh; see [docs/automation.md](docs/automation.md).

| Workflow | What it does |
|---|---|
| `bump-fedora.yml` | Weekly: newest Fedora kernel, grub and shim from Koji. |
| `bump-bazzite.yml` | Weekly: newest Bazzite `ogc` / `ogc-lts` kernels, akmods layers and NVIDIA. |
| `bump-opensuse.yml` | Weekly: newest Tumbleweed snapshot, repinned as a whole, then the kernel, KMPs and boot chain are built and the openSUSE VM checks run. |
| `update-flake-lock.yml` | Weekly: `nix flake update` and the flake checks. |
| `check-pins.yml` | Weekly and on PRs touching `pkgs/` or `scripts/`: the script tests, then every pinned artifact is fetched and unpacked. |
| `build-kernels.yml` | On pushes and PRs touching the flake or `pkgs/`: builds every kernel. |

The bump workflows commit straight to the default branch, and say in the commit
(and in an issue) when the build or the checks failed. **A bump changes which
signed boot chain the EAC entry runs**: read the commit, and boot the new entry
and run `eacnix-check` before relying on it.

### To bump a vendor by hand

```bash
# Fedora
python3 scripts/bump_fedora.py
nix build .#fedora-kernel.vendored && cp -L --no-preserve=mode result/* pkgs/fedora/

# Bazzite
python3 scripts/bump_bazzite.py
nix build .#bazzite-kernel.vendored && cp -L --no-preserve=mode result/* pkgs/bazzite/ogc/
nix build .#bazzite-lts-kernel.vendored && cp -L --no-preserve=mode result/* pkgs/bazzite/ogc-lts/

# openSUSE (YYYYMMDD optional: defaults to the newest snapshot under /history)
nix shell nixpkgs#python3 nixpkgs#rpm nixpkgs#cpio nixpkgs#zstd -c \
  python3 scripts/bump_opensuse.py [--snapshot YYYYMMDD]
nix build .#opensuse-kernel.vendored && cp -L --no-preserve=mode result/* pkgs/opensuse/
```

Then run `nix flake check` (the VM tests need KVM) before committing.

## Development

```bash
python3 -m unittest discover -s scripts -v   # offline tests of the pin scripts (network mocked)
nix build .#opensuse-kernel                  # build one kernel (also: fedora-kernel, bazzite-kernel, bazzite-lts-kernel)
nix build .#checks.x86_64-linux.kernel-vm-opensuse
nix fmt                                      # nixfmt
```

## Credits

- [samos667/eacnix](https://github.com/samos667/eacnix): the original project
  this is forked from.
- The vendors whose signed kernels it boots: Fedora, Universal Blue / Bazzite and
  the Open Gaming Collective, and openSUSE.
