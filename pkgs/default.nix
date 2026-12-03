{ pkgs }:

let
  fedoraSources = import ./fedora/sources.nix;
  bazziteSources = import ./bazzite/sources.nix;
  opensuseSources = import ./opensuse/sources.nix;

  # Everything eacnix takes from one vendor, for modules/eacnix.nix to pick
  # from with `eacnix.vendor`. `bootKind` is a key of CHAINS in eacnix-boot.py.
  vendor =
    {
      kernel,
      bootChain,
      # Directory of the chain's files inside `bootChain`.
      chainDir,
      # "shim-grub" (Fedora's shim and grub) or "systemd-boot" (the vendor's
      # signed systemd-boot, started by the firmware itself).
      bootKind ? "shim-grub",
      # Well-known MOK certificates the vendor's boot path needs enrolled.
      moks ? [ ],
      # CA certificates (DER) the firmware's db must hold for the boot path to
      # start (`sbctl enroll-keys --custom`).
      dbCerts ? [ ],
      # NVIDIA's driver with the vendor's signed open modules (`.open`), or
      # null when the vendor ships none.
      nvidia ? null,
      # The vendor's signed out-of-tree modules (name -> module package).
      kmps ? { },
      # Replaces the shim-based check, for chains without a shim.
      check ? null,
    }:
    {
      inherit
        kernel
        bootChain
        chainDir
        bootKind
        moks
        dbCerts
        nvidia
        kmps
        ;
      linuxPackages = pkgs.linuxPackagesFor kernel;
      eacnix-check =
        if check != null then
          check
        else
          pkgs.callPackage ./eacnix-check {
            shim = "${bootChain}/${chainDir}/shimx64.efi";
            wellKnownMoks = moks;
          };
    };
in
rec {
  fedora-kernel = pkgs.callPackage ./fedora/kernel.nix {
    sources = fedoraSources;
    # Otherwise callPackage fills it from pkgs.kernelPatches.
    kernelPatches = [ ];
  };
  fedora-boot-chain = pkgs.callPackage ./fedora/boot-chain.nix { sources = fedoraSources; };

  # Bazzite's two kernel flavours (see bazzite/sources.nix), each with the
  # NVIDIA modules Universal Blue builds for it.
  bazzite-kernel = pkgs.callPackage ./bazzite/kernel.nix {
    sources = bazziteSources.ogc // {
      inherit (bazziteSources) release;
    };
    kernelPatches = [ ];
  };
  bazzite-nvidia = pkgs.callPackage ./bazzite/nvidia.nix {
    sources = bazziteSources.ogc;
    linuxPackages = vendors.bazzite.linuxPackages;
  };
  bazzite-lts-kernel = pkgs.callPackage ./bazzite/kernel.nix {
    sources = bazziteSources.ogc-lts // {
      inherit (bazziteSources) release;
    };
    kernelPatches = [ ];
  };
  bazzite-lts-nvidia = pkgs.callPackage ./bazzite/nvidia.nix {
    sources = bazziteSources.ogc-lts;
    linuxPackages = vendors.bazzite-lts.linuxPackages;
  };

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

  vendors = {
    opensuse = vendor {
      kernel = opensuse-kernel;
      bootChain = opensuse-boot-chain;
      chainDir = "EFI/opensuse";
      bootKind = "systemd-boot";
      dbCerts = [ "${opensuse-boot-chain}/opensuse-ca.der" ];
      nvidia = opensuse-nvidia;
      kmps = opensuse-kmps;
      check = pkgs.callPackage ./opensuse/eacnix-check { ca = "${opensuse-boot-chain}/opensuse-ca.der"; };
    };
    fedora = vendor {
      kernel = fedora-kernel;
      bootChain = fedora-boot-chain;
      chainDir = "EFI/fedora";
    };
    # Bazzite boots through Fedora's shim and grub; shim accepts its kernel
    # through Universal Blue's MOK. modules/eacnix.nix picks the flavour
    # (`eacnix.bazzite.kernel`).
    bazzite = vendor {
      kernel = bazzite-kernel;
      bootChain = fedora-boot-chain;
      chainDir = "EFI/fedora";
      moks = [ bazzite-kernel.mokCert ];
      nvidia = bazzite-nvidia;
    };
    bazzite-lts = vendor {
      kernel = bazzite-lts-kernel;
      bootChain = fedora-boot-chain;
      chainDir = "EFI/fedora";
      moks = [ bazzite-lts-kernel.mokCert ];
      nvidia = bazzite-lts-nvidia;
    };
  };

  linuxPackages-fedora = vendors.fedora.linuxPackages;
  linuxPackages-bazzite = vendors.bazzite.linuxPackages;
  linuxPackages-bazzite-lts = vendors.bazzite-lts.linuxPackages;
  linuxPackages-opensuse = vendors.opensuse.linuxPackages;

  eacnix-boot = pkgs.callPackage ./eacnix-boot { };
  # The check as packaged for Fedora; the module uses its vendor's.
  inherit (vendors.fedora) eacnix-check;
}
