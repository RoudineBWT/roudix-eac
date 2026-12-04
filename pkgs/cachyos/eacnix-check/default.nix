# eacnix-check for the CachyOS path: same checks as the openSUSE one
# (../../opensuse/eacnix-check). There is no shim here, so no MOK lists or PCR 4
# shim chain to parse: it checks the requirements through the running system's
# own interfaces. Same command line, same output format.
{
  lib,
  writeShellApplication,
  makeWrapper,
  runCommand,
  coreutils,
  gnugrep,
  mokutil,
  systemd,
  # The CachyOS EAC CA (DER) that has to be in the firmware's db.
  ca,
}:

let
  unwrapped = writeShellApplication {
    name = "eacnix-check";
    runtimeInputs = [
      coreutils
      gnugrep
      mokutil
      systemd
    ];
    text = builtins.readFile ./check.sh;
  };
in
runCommand "eacnix-check"
  {
    nativeBuildInputs = [ makeWrapper ];
    meta.mainProgram = "eacnix-check";
  }
  ''
    makeWrapper ${lib.getExe unwrapped} $out/bin/eacnix-check --add-flags "--ca ${ca}"
  ''
