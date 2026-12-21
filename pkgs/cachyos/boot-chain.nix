# CachyOS's signed systemd-boot, byte-for-byte, and the CachyOS EAC CA
# certificate. Same shape as ../opensuse/boot-chain.nix: no shim, no grub; the
# firmware starts systemd-boot directly, which works once the CA is in the
# firmware's `db` (`sbctl enroll-keys --custom`, see `dbCerts` in
# modules/eacnix.nix), so no MOK is involved.
#
#   $out/EFI/cachyos-eac/systemd-bootx64.efi   signed by the CachyOS EAC CA, never re-sign it
#   $out/cachyos-eac-ca.der, cachyos-eac-ca.pem   the CA (DER for sbctl, PEM for sbverify)
{
  lib,
  stdenvNoCC,
  callPackage,
  zstd,
  sbsigntool,
  openssl,
  sources,
}:

let
  unpack = import ./unpack.nix;
  fetchPkg = callPackage ./fetch-pkg.nix { };
in
stdenvNoCC.mkDerivation {
  pname = "cachyos-boot-chain";
  version = "systemd-boot-${sources.systemd-boot.version}";

  bootPkg = fetchPkg sources.systemd-boot;
  keyPkg = fetchPkg sources.signing-key;
  nativeBuildInputs = [
    zstd
    sbsigntool
    openssl
  ];

  dontUnpack = true;
  dontFixup = true;

  installPhase = ''
    runHook preInstall

    ${unpack}
    cachyos_extract $bootPkg usr/lib/systemd/boot/efi/systemd-bootx64.efi.signed
    cachyos_extract $keyPkg usr/share/cachyos-eac/cachyos-eac-ca.der

    mkdir -p $out/EFI/cachyos-eac
    cp usr/lib/systemd/boot/efi/systemd-bootx64.efi.signed $out/EFI/cachyos-eac/systemd-bootx64.efi
    cp usr/share/cachyos-eac/cachyos-eac-ca.der $out/cachyos-eac-ca.der
    openssl x509 -inform DER -in $out/cachyos-eac-ca.der -out $out/cachyos-eac-ca.pem

    ${lib.optionalString (sources.ca.fingerprint != null) ''
      # Pin the exact CA, so a tampered package can't swap it out.
      fp=$(openssl x509 -in $out/cachyos-eac-ca.pem -noout -fingerprint -sha256 | cut -d= -f2)
      test "$fp" = "${sources.ca.fingerprint}"
    ''}

    # Signed by that CA, exactly once (a second signature would be our own).
    sbverify --cert $out/cachyos-eac-ca.pem $out/EFI/cachyos-eac/systemd-bootx64.efi
    test "$(sbverify --list $out/EFI/cachyos-eac/systemd-bootx64.efi | grep -c '^signature [0-9]')" = 1

    runHook postInstall
  '';

  meta = {
    description = "CachyOS's signed systemd-boot and EAC Secure Boot CA";
    platforms = [ "x86_64-linux" ];
    sourceProvenance = [ lib.sourceTypes.binaryNativeCode ];
  };
}
