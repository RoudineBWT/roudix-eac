{ pkgs }:

let
  opensuseSources = import ./opensuse/sources.nix;
  cachyosSources = import ./cachyos/sources.nix;

  # Everything eacnix takes from one vendor, for modules/eacnix.nix to pick
  # from with `eacnix.vendor`. Both vendors boot their own signed systemd-boot,
  # which the firmware starts directly: no shim, no grub, no MOK.
  vendor =
    {
      kernel,
      bootChain,
      # Directory of the chain's files inside `bootChain`.
      chainDir,
      # Key of CHAINS in eacnix-boot.py.
      bootKind ? "systemd-boot",
      # CA certificates (DER) the firmware's db must hold for the boot path to
      # start (`sbctl enroll-keys --custom`).
      dbCerts ? [ ],
      # NVIDIA's driver with the vendor's signed modules, as an attrset by
      # flavor ({ open = ...; proprietary = ...; }), or null when the vendor
      # ships none.
      nvidia ? null,
      # The vendor's signed out-of-tree modules (name -> module package).
      kmps ? { },
      check,
    }:
    {
      inherit
        kernel
        bootChain
        chainDir
        bootKind
        dbCerts
        nvidia
        kmps
        ;
      linuxPackages = pkgs.linuxPackagesFor kernel;
      eacnix-check = check;
    };
in
rec {
  # openSUSE Tumbleweed's kernel behind its signed systemd-boot, which the
  # firmware starts directly once openSUSE's CA is in its db. No shim, no MOK.
  opensuse-boot-chain = pkgs.callPackage ./opensuse/boot-chain.nix { sources = opensuseSources; };
  opensuse-kernel = pkgs.callPackage ./opensuse/kernel.nix {
    sources = opensuseSources;
    caPem = "${opensuse-boot-chain}/opensuse-ca.pem";
    # Otherwise callPackage fills it from pkgs.kernelPatches.
    kernelPatches = [ ];
  };
  opensuse-buildKmp = pkgs.callPackage ./opensuse/kmp.nix { sources = opensuseSources; };
  opensuse-kmps = pkgs.lib.mapAttrs (
    name: kmp:
    opensuse-buildKmp {
      pname = "${name}-opensuse";
      inherit (kmp) version urls hash;
    }
  ) opensuseSources.kmps;
  opensuse-nvidia =
    if opensuseSources.nvidia == null then
      null
    else
      pkgs.callPackage ./opensuse/nvidia.nix {
        buildKmp = opensuse-buildKmp;
        sources = opensuseSources;
        linuxPackages = vendors.opensuse.linuxPackages;
      };

  # CachyOS's linux-cachyos-eac behind its signed systemd-boot, started the
  # same way once the CachyOS EAC CA is in the firmware's db.
  cachyos-boot-chain = pkgs.callPackage ./cachyos/boot-chain.nix { sources = cachyosSources; };
  cachyos-kernel = pkgs.callPackage ./cachyos/kernel.nix {
    sources = cachyosSources;
    caPem = "${cachyos-boot-chain}/cachyos-eac-ca.pem";
    # Otherwise callPackage fills it from pkgs.kernelPatches.
    kernelPatches = [ ];
  };
  cachyos-buildKmod = pkgs.callPackage ./cachyos/kmod.nix { sources = cachyosSources; };
  cachyos-kmps = pkgs.lib.mapAttrs (
    name: kmod:
    cachyos-buildKmod {
      pname = "${name}-cachyos";
      inherit (kmod) version url hash;
    }
  ) cachyosSources.kmods;
  cachyos-nvidia = pkgs.callPackage ./cachyos/nvidia.nix {
    buildKmod = cachyos-buildKmod;
    sources = cachyosSources;
    linuxPackages = vendors.cachyos.linuxPackages;
  };

  vendors = {
    opensuse = vendor {
      kernel = opensuse-kernel;
      bootChain = opensuse-boot-chain;
      chainDir = "EFI/opensuse";
      dbCerts = [ "${opensuse-boot-chain}/opensuse-ca.der" ];
      nvidia = if opensuse-nvidia == null then null else { open = opensuse-nvidia; };
      kmps = opensuse-kmps;
      check = pkgs.callPackage ./opensuse/eacnix-check { ca = "${opensuse-boot-chain}/opensuse-ca.der"; };
    };
    cachyos = vendor {
      kernel = cachyos-kernel;
      bootChain = cachyos-boot-chain;
      chainDir = "EFI/cachyos-eac";
      dbCerts = [ "${cachyos-boot-chain}/cachyos-eac-ca.der" ];
      nvidia = cachyos-nvidia;
      kmps = cachyos-kmps;
      check = pkgs.callPackage ./cachyos/eacnix-check { ca = "${cachyos-boot-chain}/cachyos-eac-ca.der"; };
    };
  };

  linuxPackages-opensuse = vendors.opensuse.linuxPackages;
  linuxPackages-cachyos = vendors.cachyos.linuxPackages;

  eacnix-boot = pkgs.callPackage ./eacnix-boot { };
  # The check as packaged for openSUSE; the module uses its vendor's.
  inherit (vendors.opensuse) eacnix-check;
}
