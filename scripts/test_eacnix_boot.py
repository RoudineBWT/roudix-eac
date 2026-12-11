"""Offline tests for pkgs/eacnix-boot/eacnix-boot.py: the firmware entry and the ESP files after a vendor switch."""

import importlib.util
import os
import shutil
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path
from unittest import mock

SRC = Path(__file__).resolve().parent.parent / "pkgs/eacnix-boot/eacnix-boot.py"
spec = importlib.util.spec_from_file_location("eacnix_boot", SRC)
eb = importlib.util.module_from_spec(spec)
spec.loader.exec_module(eb)

SHIM = r"\EFI\eacnix\shimx64.efi"
SDBOOT = r"\EFI\eacnix\systemd-bootx64.efi"


def listing(loader, new_format=False):
    """`efibootmgr -v`: `.../File(path)` in older versions, `.../path` in newer ones."""
    where = f"/{loader}" if new_format else f"/File({loader})"
    return (
        "BootCurrent: 0001\nBootOrder: 0001,0003\n"
        "Boot0001* Limine\tHD(1,GPT,aa,0x800,0x100000)/File(\\EFI\\limine\\BOOTX64.EFI)\n"
        f"Boot0003* NixOS EAC\tHD(1,GPT,aa,0x800,0x100000){where}\n"
    )


class FirmwareEntry(unittest.TestCase):
    def run_register(self, existing_loader, kind, new_format=False):
        calls = []

        def fake_efibootmgr(*argv):
            calls.append(argv)
            if argv in ((), ("--verbose",)):
                return listing(existing_loader, new_format) if existing_loader else "BootOrder: 0001\n"
            return ""

        args = Namespace(label="NixOS EAC", kind=kind, esp="/boot")
        with mock.patch.object(eb, "efibootmgr", fake_efibootmgr), \
             mock.patch.object(eb.subprocess, "run", return_value=mock.Mock(stdout="/dev/nvme0n1p1\n")), \
             mock.patch.object(eb.os.path, "realpath", lambda p: p), \
             mock.patch("builtins.open", mock.mock_open(read_data="1\n")):
            eb.register(args, "EFI/eacnix")
        return calls

    def test_reads_the_loader_of_an_entry(self):
        with mock.patch.object(eb, "efibootmgr", lambda *a: listing(SHIM)):
            self.assertEqual(eb.entry_loader("0003"), SHIM)
            self.assertIsNone(eb.entry_loader("0009"))

    def test_reads_the_loader_in_newer_efibootmgr_format(self):
        with mock.patch.object(eb, "efibootmgr", lambda *a: listing(SHIM, new_format=True)):
            self.assertEqual(eb.entry_loader("0003"), SHIM)

    def test_vendor_switch_recreates_the_entry_in_newer_format(self):
        calls = self.run_register(SHIM, "systemd-boot", new_format=True)
        self.assertIn(("--delete-bootnum", "--bootnum", "0003"), calls)

    def test_unreadable_entry_is_left_alone(self):
        with mock.patch.object(eb, "efibootmgr", lambda *a: "Boot0003* NixOS EAC\tVenHw(xx)\n"):
            self.assertIsNone(eb.entry_loader("0003"))

    def test_same_loader_is_left_alone(self):
        calls = self.run_register(SHIM, "shim-grub")
        self.assertFalse([c for c in calls if c and c[0] in ("--delete-bootnum", "--create-only")])

    def test_case_of_the_path_does_not_matter(self):
        calls = self.run_register(SHIM.upper(), "shim-grub")
        self.assertFalse([c for c in calls if c and c[0] in ("--delete-bootnum", "--create-only")])

    def test_vendor_switch_recreates_the_entry(self):
        calls = self.run_register(SHIM, "systemd-boot")
        self.assertIn(("--delete-bootnum", "--bootnum", "0003"), calls)
        create = next(c for c in calls if c and c[0] == "--create-only")
        self.assertEqual(create[create.index("--loader") + 1], SDBOOT)
        self.assertLess(calls.index(("--delete-bootnum", "--bootnum", "0003")), calls.index(create))

    def test_missing_entry_is_created(self):
        calls = self.run_register(None, "systemd-boot")
        self.assertFalse([c for c in calls if c and c[0] == "--delete-bootnum"])
        self.assertTrue([c for c in calls if c and c[0] == "--create-only"])


class OneShot(unittest.TestCase):
    def test_bootctl_is_used_when_it_works(self):
        with mock.patch.object(eb.subprocess, "run") as run, mock.patch("builtins.open") as op:
            eb.set_oneshot("eacnix-generation-1.conf")
        run.assert_called_once_with(["bootctl", "set-oneshot", "eacnix-generation-1.conf"], check=True)
        op.assert_not_called()

    def test_falls_back_to_the_efi_variable_when_bootctl_refuses(self):
        with tempfile.TemporaryDirectory() as d, \
             mock.patch.object(eb, "EFIVARS", d), \
             mock.patch.object(eb.subprocess, "run", side_effect=eb.subprocess.CalledProcessError(1, "bootctl")):
            eb.set_oneshot("eacnix-generation-1.conf")
            data = (Path(d) / f"LoaderEntryOneShot-{eb.LOADER_GUID}").read_bytes()
        self.assertEqual(data[:4], b"\x07\x00\x00\x00")
        self.assertEqual(data[4:].decode("utf-16-le"), "eacnix-generation-1.conf\0")


class VendorSwitchOnTheEsp(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.esp = Path(self.tmp) / "esp"
        self.chain = Path(self.tmp) / "chain/EFI/vendor"
        self.chain.mkdir(parents=True)
        for f in ("shimx64.efi", "mmx64.efi", "grubx64.efi", "systemd-bootx64.efi"):
            (self.chain / f).write_bytes(b"x")
        self.dest = self.esp / "EFI/eacnix"

    def install(self, kind):
        args = Namespace(
            kind=kind, esp=str(self.esp), dir="eacnix", chain=str(self.chain.parent.parent),
            chain_dir="EFI/vendor", profile="", subpath="", generations=3, timeout=3,
            register=False, add_to_boot_order=False, label="NixOS EAC",
        )
        with mock.patch.object(eb, "generations", lambda *a, **k: []), mock.patch.object(eb, "hide", lambda a: None):
            eb.install(args)

    def test_shim_grub_to_systemd_boot(self):
        self.install("shim-grub")
        self.assertTrue((self.dest / "grub.cfg").exists())
        self.install("systemd-boot")
        self.assertEqual(sorted(p.name for p in self.dest.iterdir() if p.is_file()), ["systemd-bootx64.efi"])
        self.assertFalse((self.dest / "entries").exists())

    def test_systemd_boot_to_shim_grub_keeps_the_main_bootloaders_entries(self):
        self.install("systemd-boot")
        entries = self.esp / "loader/entries"
        (entries / "eacnix-generation-3.conf").write_text("title x\n")
        (entries / "nixos-generation-1.conf").write_text("title main\n")
        self.install("shim-grub")
        self.assertFalse((entries / "eacnix-generation-3.conf").exists())
        self.assertTrue((entries / "nixos-generation-1.conf").exists())
        self.assertFalse((self.dest / "systemd-bootx64.efi").exists())
        self.assertTrue((self.dest / "shimx64.efi").exists())


if __name__ == "__main__":
    unittest.main()
