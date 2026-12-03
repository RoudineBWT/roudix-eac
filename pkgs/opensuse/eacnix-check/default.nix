# eacnix-check for the openSUSE path. The shim/grub variant (../../eacnix-check)
# reads shim's MOK lists and the PCR 4 chain of shim -> grub -> kernel; neither
# exists here, so this one checks the same requirements through the running
# system's own interfaces. Same command line, same output format.
{
  lib,
  writeShellApplication,
  makeWrapper,
  runCommand,
  coreutils,
  gnugrep,
  mokutil,
  systemd,
  # The openSUSE Secure Boot CA (DER) that has to be in the firmware's db.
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
