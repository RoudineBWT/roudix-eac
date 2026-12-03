# NVIDIA's driver for the openSUSE path: openSUSE's signed build of NVIDIA's
# open kernel modules (`nvidia-open-driver-G06-signed-kmp-default`), signed
# with the same key as the kernel, and NVIDIA's userspace at the same version.
# Turing (GTX 16xx / RTX 20xx) and newer only: those are the open modules.
#
# No MOK is needed: the kernel trusts the modules through the openSUSE keys
# built into its vmlinuz. Same shape as ../bazzite/nvidia.nix.
{
  lib,
  buildKmp,
  # linuxPackagesFor the openSUSE kernel, for nixpkgs' NVIDIA builder.
  linuxPackages,
  sources,
}:

let
  inherit (sources) nvidia;

  modules = buildKmp {
    pname = "nvidia-open-opensuse";
    version = nvidia.version;
    inherit (nvidia.kmp) urls hash;
    nvidiaVersion = nvidia.version;
    description = "openSUSE-signed NVIDIA open GPU kernel modules ${nvidia.version} for ${sources.kernel.modDirVersion}";
  };
in
# The GSP firmware comes from NVIDIA's .run (nixpkgs extracts it only when it
# builds the open modules itself, hence `firmware = true`). NixOS's
# hardware.nvidia installs `.open`; nothing is built against the kernel tree.
((linuxPackages.nvidiaPackages.mkDriver nvidia.userspace).override { firmware = true; }).overrideAttrs
  (old: {
    passthru = old.passthru // {
      open = modules;
      mod = throw "eacnix: openSUSE's kernel only has NVIDIA's open modules (hardware.nvidia.open = true).";
    };
  })
