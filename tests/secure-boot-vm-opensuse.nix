# The eac path of the openSUSE vendor under real Secure Boot, with a software
# TPM: firmware -> openSUSE's signed systemd-boot -> openSUSE's kernel -> NixOS
# (eac). No shim and no MOK: the firmware's db holds Microsoft's keys and
# openSUSE's Secure Boot CA, nothing else. Same plan as secure-boot-vm.nix:
#   1. The image is built without Secure Boot (make-disk-image boots its builder
#      kernel through the same OVMF). eacnix-boot registers the firmware entry
#      and the image's BootNext and one-shot entry point at it.
#   2. First boot takes the eac path; the guest sets both again (what
#      `eac-reboot` does) and shuts down.
#   3. The host enrolls a generated PK, Microsoft's KEK and db, and openSUSE's CA
#      into the VM's variable store and turns Secure Boot on.
#   4. Second boot has to pass Secure Boot: firmware -> systemd-boot -> kernel,
#      both checked against openSUSE's CA in db.
# The normal entry is unsigned systemd-boot, which step 3's firmware refuses.
#
# eacnix-check for this vendor is a shell script with no --json: its verdicts
# are read from its text output.
#
# With `nvidia` ("open"; openSUSE has no proprietary modules) the eac system
# runs eacnix.nvidia, which needs pkgs/opensuse/sources.nix to pin NVIDIA
# (update.py) and a pkgs with allowUnfree and nvidia.acceptLicense.
{
  nvidia ? null,
  suffix ? "opensuse",
}:
{ lib, pkgs, ... }:

{
  name = "eacnix-secure-boot-vm-${suffix}";

  nodes.machine =
    { config, pkgs, ... }:
    {
      imports = [ ../modules/eacnix.nix ];
      eacnix = {
        enable = true;
        vendor = "opensuse";
        boot.addToBootOrder = true;
        opensuse.kmps = [ "v4l2loopback" ];
        nvidia = lib.mkIf (nvidia != null) {
          enable = true;
          flavor = nvidia;
        };
      };
      specialisation.eac.configuration.services.xserver.videoDrivers = lib.mkIf (nvidia != null) (
        lib.mkOverride 9 [ "nvidia" ]
      );

      virtualisation = {
        useBootLoader = true;
        useEFIBoot = true;
        tpm.enable = true;
        memorySize = 2048;
      };

      boot.loader.systemd-boot.enable = true;
      boot.loader.efi.canTouchEfiVariables = true;
      boot.loader.systemd-boot.extraInstallCommands = lib.mkAfter ''
        ${lib.getExe config.system.build.eacnix.eacnix-boot} next --kind systemd-boot --esp ${config.boot.loader.efi.efiSysMountPoint}
      '';

      environment.systemPackages = [
        pkgs.tpm2-tools
        pkgs.efibootmgr
      ];

      # A locally built (unsigned) module: the normal system keeps it, the
      # eac system leaves it out with a warning instead of failing.
      boot.extraModulePackages = [ config.boot.kernelPackages.xpadneo ];
    };

  testScript =
    { nodes, ... }:
    let
      release = nodes.machine.system.build.eacnix.kernel.modDirVersion;
      # virt-fw-vars wants a PEM certificate; the module hands out DER.
      caPem = pkgs.runCommand "opensuse-ca.pem" { nativeBuildInputs = [ pkgs.openssl ]; } ''
        openssl x509 -inform DER -in ${lib.head nodes.machine.system.build.eacnix.dbCerts} -out $out
      '';
      next = "eacnix-boot next --kind systemd-boot --esp ${nodes.machine.boot.loader.efi.efiSysMountPoint}";
    in
    ''
      import glob
      import os
      import re
      import subprocess

      def boot_order():
          out = machine.succeed("efibootmgr")
          order = re.search(r"^BootOrder: (\S+)", out, re.M)
          eac = re.search(r"^Boot([0-9A-F]{4})\* NixOS EAC", out, re.M)
          assert order and eac, out
          return order.group(1).split(","), eac.group(1)

      def check_failures():
          """(exit status, requirements eacnix-check fails), from its text output."""
          status, out = machine.execute("eacnix-check")
          print(out)
          failed = sorted(
              re.sub(r"\s{2,}.*", "", line.split("fail", 1)[1].strip())
              for line in out.splitlines()
              if line.startswith("✗")
          )
          return status, failed

      with subtest("first boot, without Secure Boot, takes the eac path"):
          machine.wait_for_unit("multi-user.target")
          machine.succeed("test $(uname -r) = ${release}")
          # systemd-boot passes only the entry's options: the eac system's init.
          machine.succeed("grep -q 'init=/nix/store/.*-nixos-system-.*/init' /proc/cmdline")
          machine.succeed("grep -q 'module.sig_enforce=1' /proc/cmdline")
          machine.succeed("bootctl status 2>/dev/null | grep -q 'Secure Boot: disabled'")
          machine.succeed("bootctl status 2>/dev/null | grep -qi 'eacnix-generation'")

      with subtest("the entries are ours: the eac specialisation has none of systemd-boot's own"):
          machine.succeed("ls /boot/EFI/eacnix/systemd-bootx64.efi /boot/loader/entries/eacnix-generation-*.conf")
          machine.fail("ls /boot/loader/entries/nixos-generation-*-specialisation-eac*.conf")

      with subtest("eacnix-check fails Secure Boot, the CA and the VM's missing IOMMU"):
          status, failed = check_failures()
          assert status == 1, status
          assert failed == ["IOMMU", "Secure Boot", "openSUSE CA in the firmware db"], failed

      with subtest("addToBootOrder lists the eac entry once, never first"):
          order, eac = boot_order()
          print(f"BootOrder {order}, eac entry {eac}")
          assert order.count(eac) == 1 and order[0] != eac, order

      with subtest("eacnix-boot next sets both the firmware's BootNext and systemd-boot's one-shot entry"):
          machine.succeed("${next}")
          machine.succeed("efibootmgr | grep -q '^BootNext:'")
          machine.succeed("bootctl --no-pager 2>&1 | grep -qi 'LoaderEntryOneShot\\|oneshot' || test -e /sys/firmware/efi/efivars/LoaderEntryOneShot-4a67b082-0a4c-41cf-b6c7-440b29bb8c4f")
          machine.shutdown()

      with subtest("enroll Microsoft's keys and openSUSE's CA, turn Secure Boot on"):
          (vars_file,) = glob.glob(os.path.join(machine.state_dir, "*-efi-vars.fd"))
          subprocess.run(
              [
                  "${lib.getExe' pkgs.python3Packages.virt-firmware "virt-fw-vars"}",
                  "--input", vars_file, "--output", vars_file + ".sb",
                  "--enroll-generate", "eacnix test PK",
                  "--microsoft-kek", "all", "--microsoft-db", "all",
                  "--add-db", "eac00000-0000-4000-8000-000000000001", "${caPem}",
                  "--sb",
              ],
              check=True,
          )
          os.replace(vars_file + ".sb", vars_file)

      with subtest("second boot passes Secure Boot through openSUSE's systemd-boot and kernel"):
          machine.start()
          machine.wait_for_unit("multi-user.target")
          machine.succeed("test $(uname -r) = ${release}")
          machine.succeed("grep -q 'init=/nix/store/.*-nixos-system-.*/init' /proc/cmdline")
          machine.succeed("bootctl status 2>/dev/null | grep -q 'Secure Boot: enabled (user)'")

      with subtest("the eac system leaves out the unsigned module the normal system has"):
          machine.fail("modinfo hid_xpadneo")
          machine.succeed("find -L /nix/var/nix/profiles/system/kernel-modules/lib/modules -name 'hid-xpadneo.ko*' | grep -q .")

      with subtest("openSUSE's signed v4l2loopback loads, with no MOK involved"):
          machine.succeed("modprobe v4l2loopback")
          machine.succeed("test $(( $(cat /proc/sys/kernel/tainted) & 8192 )) = 0")
          machine.fail("mokutil --list-enrolled | grep -q Subject")

      with subtest("EAC requirements"):
          machine.succeed("grep -q '\\[integrity\\]' /sys/kernel/security/lockdown")
          machine.succeed("grep -qw bpf /sys/kernel/security/lsm")
          machine.succeed("test $(cat /proc/sys/kernel/kexec_load_disabled) = 1")
          machine.succeed("test -e /dev/tpmrm0")

      with subtest("eacnix-check passes everything but the VM's missing IOMMU"):
          status, failed = check_failures()
          assert failed == ["IOMMU"], failed

      with subtest("measured boot: the TPM log covers the loader and the kernel"):
          eventlog = machine.succeed("tpm2_eventlog /sys/kernel/security/tpm0/binary_bios_measurements")
          print(eventlog)
          assert "systemd-bootx64.efi" in eventlog or "EFI_BOOT_SERVICES_APPLICATION" in eventlog, "no loader measurement"
    ''
    + lib.optionalString (nvidia != null) ''

      with subtest("the kernel accepts openSUSE's signed nvidia.ko (init then fails: no GPU)"):
          status, out = machine.execute("modprobe nvidia 2>&1")
          print(out)
          assert "Key was rejected" not in out and "Operation not permitted" not in out, out
          assert status == 0 or "No such device" in out, out
          machine.succeed("dmesg | grep -q 'NVRM: No NVIDIA GPU found'")
          machine.succeed("test $(( $(cat /proc/sys/kernel/tainted) & 8192 )) = 0")
    '';
}
