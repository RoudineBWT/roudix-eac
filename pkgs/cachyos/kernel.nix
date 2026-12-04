# CachyOS's EAC kernel and modules, unpacked from the `linux-cachyos-eac`
# package. The rest is shared with every vendor; see ../vendor-kernel.nix.
#
# vmlinuz is signed by the CachyOS EAC CA, which the firmware has to hold in
# its `db` (see boot-chain.nix). The modules carry signatures from keys built
# into this exact vmlinuz, and CachyOS's out-of-tree packages (kmod.nix) are
# signed the same way. Nothing here may modify them, hence no fixup phase and a
# build that ends by checking signatures.
{
  lib,
  stdenvNoCC,
  fetchurl,
  zstd,
  xz,
  sbsigntool,
  callPackage,
  sources,
  # CachyOS EAC CA, as PEM (from boot-chain.nix).
  caPem,
  kernelPatches ? [ ],
  randstructSeed ? "",
  features ? { },
}:

let
  inherit (sources.kernel) version modDirVersion;
  unpack = import ./unpack.nix;
in
callPackage ../vendor-kernel.nix {
  vendor = "cachyos";
  vendorName = "CachyOS";
  inherit (sources) release;
  inherit (sources.kernel) version modDirVersion upstream;
  configfile = ./kernel-config;
  moduleList = ./kernel-modules.list;
  inherit kernelPatches randstructSeed features;

  unpacked = stdenvNoCC.mkDerivation {
    pname = "linux-cachyos-eac-pkg";
    inherit version;
    kernelPkgFile = import ./fetch-pkg.nix fetchurl sources.kernel.pkg;
    headersPkgFile = import ./fetch-pkg.nix fetchurl sources.kernel.headers;
    nativeBuildInputs = [
      zstd
      xz
      sbsigntool
    ];
    dontUnpack = true;
    dontFixup = true;

    installPhase = ''
      ${unpack}
      cachyos_extract $kernelPkgFile
      m=usr/lib/modules/${modDirVersion}
      test -f $m/vmlinuz || { echo "vmlinuz missing from the linux-cachyos-eac package (modDirVersion ${modDirVersion})" >&2; find usr/lib/modules -maxdepth 2 >&2; exit 1; }

      mkdir -p $out/modules
      cp -a $m/vmlinuz $out/
      # Only what the module tree needs: the package's pkgbase file and install-time
      # leftovers stay behind, and the index files are rebuilt by depmod
      # (see ../vendor-kernel.nix).
      cp -a $m/kernel $m/modules.builtin $m/modules.builtin.modinfo $m/modules.order $out/modules/

      sbverify --cert ${caPem} $out/vmlinuz
      test "$(sbverify --list $out/vmlinuz | grep -c '^signature [0-9]')" = 1

      # The kernel's own config is only in the headers package.
      cachyos_extract $headersPkgFile $m/build/.config
      cp $m/build/.config $out/config

      bad=0
      while IFS= read -r -d "" ko; do
        case "$ko" in
          *.zst) tailbytes=$(zstd -dc "$ko" | tail -c 28) ;;
          *.xz) tailbytes=$(xz -dc "$ko" | tail -c 28) ;;
          *) tailbytes=$(tail -c 28 "$ko") ;;
        esac
        if [ "$tailbytes" != "~Module signature appended~" ]; then
          echo "UNSIGNED module: $ko" >&2
          bad=1
        fi
      done < <(find $out/modules -name '*.ko*' -print0)
      [ $bad = 0 ]
    '';
  };
}
