{
  description = "Boot NixOS on a vendor-signed kernel (openSUSE or CachyOS) to meet EAC Linux v2's boot requirements";

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";
    # Only for checks.lanzaboote-vm; the module detects lanzaboote by itself.
    lanzaboote = {
      url = "github:nix-community/lanzaboote";
      inputs.nixpkgs.follows = "nixpkgs";
      inputs.pre-commit.follows = "";
    };
  };

  outputs =
    {
      self,
      nixpkgs,
      lanzaboote,
    }:
    let
      system = "x86_64-linux";
      pkgs = nixpkgs.legacyPackages.${system};
      eacnixPkgs = import ./pkgs { inherit pkgs; };
    in
    {
      nixosModules.default = ./modules/eacnix.nix;

      packages.${system} = {
        inherit (eacnixPkgs)
          opensuse-kernel
          opensuse-boot-chain
          cachyos-kernel
          cachyos-boot-chain
          eacnix-boot
          eacnix-check
          ;
        # openSUSE's signed KMPs (bcachefs, v4l2loopback, ...) in one derivation,
        # so the pin check can fetch them all.
        opensuse-kmps = pkgs.linkFarmFromDrvs "opensuse-kmps" (pkgs.lib.attrValues eacnixPkgs.opensuse-kmps);
        # CachyOS's signed out-of-tree modules (r8125, zfs), same reason.
        cachyos-kmps = pkgs.linkFarmFromDrvs "cachyos-kmps" (pkgs.lib.attrValues eacnixPkgs.cachyos-kmps);
      };
      # A package set, not a derivation, so it can't live in `packages`.
      legacyPackages.${system} = {
        inherit (eacnixPkgs)
          linuxPackages-opensuse
          linuxPackages-cachyos
          ;
      };

      checks.${system} = {
        # Needs pkgs/opensuse/kernel-modules.list to be current (see sources.nix).
        kernel-vm-opensuse = pkgs.testers.runNixOSTest (import ./tests/kernel-vm.nix { vendor = "opensuse"; });
        secure-boot-vm-opensuse = pkgs.testers.runNixOSTest (import ./tests/secure-boot-vm-opensuse.nix { });
        # Needs pkgs/cachyos/kernel-config and kernel-modules.list (see sources.nix).
        kernel-vm-cachyos = pkgs.testers.runNixOSTest (import ./tests/kernel-vm.nix { vendor = "cachyos"; });
        secure-boot-vm-cachyos = pkgs.testers.runNixOSTest (import ./tests/secure-boot-vm-cachyos.nix { });
        esp-full = pkgs.testers.runNixOSTest ./tests/esp-full.nix;
        lanzaboote-vm = pkgs.testers.runNixOSTest (
          import ./tests/lanzaboote-vm.nix { inherit lanzaboote; }
        );
        # kernelPackages tools that build from `kernel.src` with `kernel.stdenv`.
        kernel-tools = pkgs.linkFarmFromDrvs "eacnix-kernel-tools" (
          pkgs.lib.concatMap
            (p: [
              p.turbostat
              p.cpupower
              p.x86_energy_perf_policy
              p.usbip
              p.tmon
            ])
            [
              eacnixPkgs.linuxPackages-opensuse
              eacnixPkgs.linuxPackages-cachyos
            ]
        );
      };

      formatter.${system} = pkgs.nixfmt;
    };
}
