# NVIDIA's driver for the CachyOS path: CachyOS's signed builds of NVIDIA's
# modules, signed with the same key as the kernel, and NVIDIA's userspace at the
# same version, taken from nixpkgs. Two flavors, from the same kernel:
#   open          nvidia-open, Turing (GTX 16xx / RTX 20xx) and newer
#   proprietary   nvidia-580xx, Maxwell, Pascal and Volta
#
# No MOK is needed: the kernel trusts the modules through the keys built into
# its vmlinuz. Same idea as ../opensuse/nvidia.nix. Returns { open, proprietary }.
{
  lib,
  buildKmod,
  # linuxPackagesFor the CachyOS kernel, for nixpkgs' NVIDIA packages.
  linuxPackages,
  sources,
}:

let
  # nixpkgs' NVIDIA userspace whose version is exactly `v`.
  userspaceFor =
    flavor:
    let
      v = sources.nvidia.${flavor}.driverVersion;
      candidates = map (n: linuxPackages.nvidiaPackages.${n}) [
        "stable"
        "production"
        "latest"
        "beta"
        "legacy_580"
      ];
    in
    if v == null then
      throw "eacnix: pkgs/cachyos/sources.nix has no NVIDIA ${flavor} driver version yet. Run scripts/bump_cachyos.py (it reads it from CachyOS's package database), or set `driverVersion` by hand."
    else
      lib.findFirst (p: p.version == v) (throw "eacnix: nixpkgs has no NVIDIA ${v} userspace for CachyOS's ${flavor} modules. Build it with nvidiaPackages.mkDriver (see pkgs/opensuse/nvidia.nix) or bump nixpkgs.") candidates;

  mk =
    flavor:
    let
      s = sources.nvidia.${flavor};
      isOpen = flavor == "open";
      modules = buildKmod {
        pname = "nvidia-${flavor}-cachyos";
        inherit (s) version url hash;
        nvidiaVersion = s.driverVersion;
        description = "CachyOS-signed NVIDIA ${flavor} kernel modules ${toString s.driverVersion} for ${sources.kernel.modDirVersion}";
      };
      userspace = userspaceFor flavor;
      # The GSP firmware comes from NVIDIA's .run (nixpkgs extracts it only when
      # it builds the open modules itself, hence `firmware = true`).
      base = if isOpen then userspace.override { firmware = true; } else userspace;
    in
    base.overrideAttrs (old: {
      passthru = old.passthru // {
        open = if isOpen then modules else throw "eacnix: CachyOS's proprietary NVIDIA modules are for hardware.nvidia.open = false.";
        mod = if isOpen then throw "eacnix: CachyOS's open NVIDIA modules are for hardware.nvidia.open = true." else modules;
      };
    });
in
{
  open = mk "open";
  proprietary = mk "proprietary";
}
