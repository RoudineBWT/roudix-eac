# One of openSUSE's KMPs (kernel module packages): out-of-tree modules that
# openSUSE builds and signs for exactly this kernel, byte-for-byte. They carry
# no per-module certificate of their own: the kernel trusts them through the
# openSUSE keys built into its vmlinuz, so they load under lockdown with no
# MOK. Returns a function from one entry of `sources.kmps` to the module
# package, for boot.extraModulePackages.
{
  lib,
  stdenvNoCC,
  fetchurl,
  rpm,
  cpio,
  kmod,
  zstd,
  xz,
  sources,
}:

let
  inherit (sources.kernel) modDirVersion;
in
{
  pname,
  version,
  urls,
  hash,
  # NVIDIA's userspace must match its modules exactly; set this to check it.
  nvidiaVersion ? null,
  description ? "openSUSE-signed ${pname} kernel modules",
}:

stdenvNoCC.mkDerivation {
  inherit pname version;
  src = fetchurl { inherit urls hash; };
  nativeBuildInputs = [
    rpm
    cpio
    kmod
    zstd
    xz
  ];
  dontUnpack = true;
  dontFixup = true;

  installPhase = ''
    rpm2cpio $src > payload.cpio
    cpio -idm --quiet < payload.cpio

    d=usr/lib/modules/${modDirVersion}
    [ -d $d ] || d=lib/modules/${modDirVersion}
    if [ ! -d $d ]; then
      echo "${pname}: the rpm has no modules for ${modDirVersion}; it holds:" >&2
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
    [ $n -gt 0 ] || { echo "${pname}: the rpm holds no kernel module" >&2; exit 1; }
    [ $bad = 0 ]

    ${lib.optionalString (nvidiaVersion != null) ''
      for m in $(find $d -name 'nvidia*.ko*'); do
        v=$(modinfo -F version $m)
        if [ "$v" != ${nvidiaVersion} ]; then
          echo "$m is NVIDIA $v; pkgs/opensuse/sources.nix pins ${nvidiaVersion}" >&2
          exit 1
        fi
      done
    ''}

    mkdir -p $out/lib/modules
    cp -a $d $out/lib/modules/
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
