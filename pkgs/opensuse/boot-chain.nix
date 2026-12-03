# openSUSE's signed systemd-boot, byte-for-byte, and the openSUSE Secure Boot
# CA certificate.
#
# Unlike Fedora's chain there is no shim and no grub: the firmware starts
# systemd-boot directly, which works once the CA is in the firmware's `db`
# (`sbctl enroll-keys --custom`, see `dbCerts` in modules/eacnix.nix). That is
# also why no MOK is involved. The CA comes out of openSUSE's shim package,
# pinned by fingerprint.
#
#   $out/EFI/opensuse/systemd-bootx64.efi   signed by the openSUSE CA, never re-sign it
#   $out/opensuse-ca.der, opensuse-ca.pem   the CA (DER for sbctl, PEM for sbverify)
{
  lib,
  stdenvNoCC,
  fetchurl,
  rpm,
  cpio,
  sbsigntool,
  openssl,
  sources,
}:

stdenvNoCC.mkDerivation {
  pname = "opensuse-boot-chain";
  version = "systemd-boot-${sources.systemd-boot.version}";

  srcs = [
    (fetchurl { inherit (sources.systemd-boot) urls hash; })
    (fetchurl { inherit (sources.shim) urls hash; })
  ];
  nativeBuildInputs = [
    rpm
    cpio
    sbsigntool
    openssl
  ];

  dontUnpack = true;
  dontFixup = true;

  installPhase = ''
    runHook preInstall

    # Not a pipe: cpio stops at the trailer, and rpm2cpio's SIGPIPE would fail the build.
    for s in $srcs; do
      rpm2cpio "$s" > payload.cpio
      cpio -idm --quiet ./usr/lib/systemd/boot/efi/systemd-bootx64.efi \
        ./usr/share/efi/x86_64/shim-opensuse.der < payload.cpio
    done

    mkdir -p $out/EFI/opensuse
    cp usr/lib/systemd/boot/efi/systemd-bootx64.efi $out/EFI/opensuse/systemd-bootx64.efi
    cp usr/share/efi/x86_64/shim-opensuse.der $out/opensuse-ca.der
    openssl x509 -inform DER -in $out/opensuse-ca.der -out $out/opensuse-ca.pem

    # Pin the exact CA, so a tampered rpm can't swap it out.
    fp=$(openssl x509 -in $out/opensuse-ca.pem -noout -fingerprint -sha256 | cut -d= -f2)
    test "$fp" = "20:7C:5D:A8:02:26:97:33:F7:E6:9B:FB:38:DD:DC:35:DC:13:97:47:DC:75:1D:C9:BB:04:C6:9D:5B:EF:BB:7D"

    sbverify --cert $out/opensuse-ca.pem $out/EFI/opensuse/systemd-bootx64.efi

    runHook postInstall
  '';

  meta = {
    description = "openSUSE's signed systemd-boot and Secure Boot CA";
    platforms = [ "x86_64-linux" ];
    sourceProvenance = [ lib.sourceTypes.binaryNativeCode ];
  };
}
