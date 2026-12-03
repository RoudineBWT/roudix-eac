# openSUSE Tumbleweed's signed kernel and modules, unpacked from the
# kernel-default RPM. The rest is shared with every vendor; see
# ../vendor-kernel.nix.
#
# vmlinuz is signed by the openSUSE Secure Boot CA, which the firmware has to
# hold in its `db` (see boot-chain.nix). Its modules carry signatures from keys
# built into this exact vmlinuz, and openSUSE's KMPs (kmp.nix) are signed with
# the same keys. Nothing here may modify them, hence no fixup phase and a build
# that ends by checking signatures.
{
  lib,
  stdenvNoCC,
  fetchurl,
  rpm,
  cpio,
  sbsigntool,
  zstd,
  xz,
  callPackage,
  sources,
  # openSUSE Secure Boot CA, as PEM (from boot-chain.nix).
  caPem,
  kernelPatches ? [ ],
  randstructSeed ? "",
  features ? { },
}:

let
  inherit (sources.kernel) version modDirVersion;
in
callPackage ../vendor-kernel.nix {
  vendor = "opensuse";
  vendorName = "openSUSE";
  inherit (sources) release;
  inherit (sources.kernel) version modDirVersion upstream;
  configfile = ./kernel-config;
  moduleList = ./kernel-modules.list;
  inherit kernelPatches randstructSeed features;

  unpacked = stdenvNoCC.mkDerivation {
    pname = "linux-opensuse-rpms";
    inherit version;
    src = fetchurl { inherit (sources.kernel.rpm) urls hash; };
    nativeBuildInputs = [
      rpm
      cpio
      sbsigntool
      zstd
      xz
    ];
    dontUnpack = true;
    dontFixup = true;

    installPhase = ''
      rpm2cpio $src > payload.cpio
      cpio -idm --quiet < payload.cpio
      m=usr/lib/modules/${modDirVersion}
      test -f $m/vmlinuz || { echo "vmlinuz missing from the kernel-default rpm" >&2; exit 1; }

      mkdir -p $out/modules
      cp -a $m/vmlinuz $m/config $out/
      # Only what the module tree needs: the vendor's install-time leftovers
      # (build/source links, hmac, ...) stay behind, and the index files are
      # rebuilt by depmod (see ../vendor-kernel.nix).
      cp -a $m/kernel $m/modules.builtin $m/modules.builtin.modinfo $m/modules.order $out/modules/

      sbverify --cert ${caPem} $out/vmlinuz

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
