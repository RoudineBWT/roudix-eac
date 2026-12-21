# One of CachyOS's `linux-cachyos-eac-*` module packages (NVIDIA, ZFS, r8125):
# out-of-tree modules CachyOS builds and signs for exactly this kernel,
# byte-for-byte. They carry no certificate of their own: the kernel trusts
# them through the keys built into its vmlinuz, so they load under lockdown
# with no MOK. Returns a function from one entry of `sources` to the module
# package, for boot.extraModulePackages.
{
  lib,
  stdenvNoCC,
  callPackage,
  zstd,
  xz,
  kmod,
  sources,
}:

let
  inherit (sources.kernel) modDirVersion;
  unpack = import ./unpack.nix;
  fetchPkg = callPackage ./fetch-pkg.nix { };
in
{
  pname,
  version,
  url,
  hash,
  # NVIDIA's userspace must match its modules exactly; set this to check it.
  nvidiaVersion ? null,
  description ? "CachyOS-signed ${pname} kernel modules",
}:

stdenvNoCC.mkDerivation {
  inherit pname version;
  src = fetchPkg { inherit url hash; };
  nativeBuildInputs = [
    zstd
    xz
    kmod
  ];
  dontUnpack = true;
  dontFixup = true;

  installPhase = ''
    ${unpack}
    cachyos_extract $src
    d=usr/lib/modules/${modDirVersion}/extramodules
    if [ ! -d $d ]; then
      echo "${pname}: the package has no extramodules for ${modDirVersion}; it holds:" >&2
      find . -type d -path '*lib/modules/*' >&2
      exit 1
    fi

    bad=0
    n=0
    while IFS= read -r -d "" ko; do
      n=$((n + 1))
      case "$ko" in
        *.zst) tailbytes=$(zstd -dc "$ko" | tail -c 28) ;;
        *.xz) tailbytes=$(xz -dc "$ko" | tail -c 28) ;;
        *) tailbytes=$(tail -c 28 "$ko") ;;
      esac
      if [ "$tailbytes" != "~Module signature appended~" ]; then
        echo "UNSIGNED module: $ko" >&2
        bad=1
      fi
    done < <(find $d -name '*.ko*' -print0)
    [ $n -gt 0 ] || { echo "${pname}: the package holds no kernel module" >&2; exit 1; }
    [ $bad = 0 ]

    ${lib.optionalString (nvidiaVersion != null) ''
      for m in $(find $d -name 'nvidia*.ko*'); do
        v=$(modinfo -F version $m)
        if [ "$v" != ${nvidiaVersion} ]; then
          echo "$m is NVIDIA $v; pkgs/cachyos/sources.nix pins ${nvidiaVersion}" >&2
          exit 1
        fi
      done
    ''}

    mkdir -p $out/lib/modules/${modDirVersion}/extra
    cp -r $d/* $out/lib/modules/${modDirVersion}/extra/
    # nixpkgs' module aggregator expects a certificate next to each external
    # module (see ../vendor-kernel.nix); the kernel's built-in keys hold the real one.
    find $out -name '*.ko*' | sed -E 's/\.(xz|zst|gz)$//; s/$/.cer/' | xargs touch
  '';

  # modules/eacnix.nix lets these through its boot.extraModulePackages check.
  passthru.eacnix.vendorSigned = true;

  meta = {
    inherit description;
    license = lib.licenses.gpl2Only;
    platforms = [ "x86_64-linux" ];
    sourceProvenance = [ lib.sourceTypes.binaryNativeCode ];
  };
}
