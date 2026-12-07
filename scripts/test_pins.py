"""Offline tests for the pin automation: parsing, rewriting and the openSUSE bump flow (network mocked).

The CachyOS bump has its own file, test_bump_cachyos.py."""

import calendar
import datetime
import os
import shutil
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import bump_opensuse  # noqa: E402
import pinlib  # noqa: E402

OPENSUSE = (HERE / "fixtures/opensuse-sources.nix").read_text()


class Basics(unittest.TestCase):
    def test_hex_to_sri_known_vector(self):
        # sha256 of the empty string
        self.assertEqual(
            pinlib.hex_to_sri("e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"),
            "sha256-47DEQpj8HBSa+/TImW+5JCeuQeRkm5NMpJWZG3hSuFU=",
        )

    def test_versions(self):
        self.assertGreater(pinlib.version_key("7.2.11"), pinlib.version_key("7.2.9"))
        self.assertGreater(pinlib.version_key("7.10.0"), pinlib.version_key("7.9.9"))
        self.assertGreater(pinlib.release_key("300.fc45"), pinlib.release_key("99.fc45"))
        self.assertEqual(pinlib.release_key("7"), 7)

    def test_listing(self):
        html = '<a href="?C=N">Name</a><a href="/packages/">Parent</a><a href="7.2.11/">7.2.11/</a><a href="x%20y.rpm">x</a>'
        self.assertEqual(pinlib.parse_listing(html), ["7.2.11/", "x y.rpm"])


class Rewrite(unittest.TestCase):
    def test_read_opensuse(self):
        self.assertEqual(pinlib.get_field(OPENSUSE, [], "snapshot"), "20261130")
        self.assertTrue(pinlib.get_field(OPENSUSE, ["kernel", "rpm"], "hash").startswith("sha256-"))

    def test_set_same_value_is_identity(self):
        old = pinlib.get_field(OPENSUSE, ["kernel"], "version")
        self.assertEqual(pinlib.set_field(OPENSUSE, ["kernel"], "version", old), OPENSUSE)

    def test_set_changes_exactly_one_line(self):
        new = pinlib.set_field(OPENSUSE, ["kernel", "rpm"], "hash", "sha256-NEW=")
        a, b = OPENSUSE.splitlines(), new.splitlines()
        self.assertEqual(len(a), len(b))
        self.assertEqual(len([i for i, (x, y) in enumerate(zip(a, b)) if x != y]), 1)
        self.assertEqual(pinlib.get_field(new, ["kernel", "rpm"], "hash"), "sha256-NEW=")


class BumpOpensuseFlow(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.dir = Path(self.tmp) / "pkgs/opensuse"
        self.dir.mkdir(parents=True)
        self.src = self.dir / "sources.nix"
        self.src.write_text(OPENSUSE)
        (self.dir / "kernel-config").write_text("CONFIG_OLD=y\n")
        self.out = Path(self.tmp) / "github_output"
        self.out.write_text("")
        patcher = mock.patch.dict(os.environ, {"GITHUB_OUTPUT": str(self.out)})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.old_cwd = os.getcwd()
        os.chdir(self.tmp)
        self.addCleanup(os.chdir, self.old_cwd)
        self.calls = []

    def run_main(self, newest, update, *argv):
        def fake_update(snapshot, no_nvidia):
            self.calls.append((snapshot, no_nvidia))
            return update(snapshot)

        with mock.patch.object(bump_opensuse, "latest_snapshot", lambda: newest), \
             mock.patch.object(bump_opensuse, "run_update", fake_update), \
             mock.patch.object(sys, "argv", ["bump", "--sources", str(self.src), *argv]):
            return bump_opensuse.main()

    def ok(self, edit):
        """An update.py that succeeds, rewriting sources.nix with `edit` and the kernel config."""
        def update(snapshot):
            text = OPENSUSE.replace('snapshot = "20261130";', f'snapshot = "{snapshot}";')
            self.src.write_text(edit(text))
            (self.dir / "kernel-config").write_text("CONFIG_NEW=y\n")
            return mock.Mock(returncode=0, stdout="", stderr="")
        return update

    def test_current_changes_nothing(self):
        self.assertEqual(self.run_main("20261130", self.ok(lambda t: t)), 0)
        self.assertEqual(self.calls, [])
        self.assertEqual(self.out.read_text().strip(), "changed=false\ntodo=false")

    def test_never_downgrades(self):
        self.run_main("20261101", self.ok(lambda t: t))
        self.assertEqual(self.calls, [])
        self.assertEqual(self.src.read_text(), OPENSUSE)

    def test_new_kernel_is_pinned(self):
        edit = lambda t: t.replace("7.3.6-2-default", "7.3.7-1-default")
        self.run_main("20261207", self.ok(edit))
        new = self.src.read_text()
        self.assertEqual(pinlib.get_field(new, [], "snapshot"), "20261207")
        self.assertEqual(pinlib.get_field(new, ["kernel"], "modDirVersion"), "7.3.7-1-default")
        self.assertEqual((self.dir / "kernel-config").read_text(), "CONFIG_NEW=y\n")
        self.assertIn("opensuse: kernel 7.3.7-1-default (snapshot 20261207)", self.out.read_text())
        summary = Path("bump-summary.md").read_text()
        self.assertIn("| kernel | `7.3.6-2-default` | `7.3.7-1-default` |", summary)
        self.assertIn("| snapshot | `20261130` | `20261207` |", summary)

    def test_nvidia_stays_unpinned(self):
        self.run_main("20261207", self.ok(lambda t: t.replace("262.2", "262.3")))
        self.assertEqual(self.calls, [("20261207", True)])

    def test_same_packages_in_a_newer_snapshot_changes_nothing(self):
        self.run_main("20261207", self.ok(lambda t: t))
        self.assertEqual(self.src.read_text(), OPENSUSE)
        self.assertEqual((self.dir / "kernel-config").read_text(), "CONFIG_OLD=y\n")
        self.assertFalse(Path("bump-summary.md").exists())
        self.assertEqual(self.out.read_text().strip(), "changed=false\ntodo=false")

    def test_unpinnable_snapshot_goes_to_todo(self):
        def update(snapshot):
            self.src.write_text("half written")
            return mock.Mock(returncode=1, stdout="", stderr="bcachefs-kmp-default: expected exactly one match, found []\n")
        self.run_main("20261207", update)
        self.assertEqual(self.src.read_text(), OPENSUSE)
        self.assertEqual((self.dir / "kernel-config").read_text(), "CONFIG_OLD=y\n")
        self.assertIn("bcachefs-kmp-default", Path("opensuse-todo.md").read_text())
        self.assertIn("todo_title=opensuse: manual bump needed (snapshot 20261207)", self.out.read_text())

    def test_explicit_snapshot_may_go_backwards(self):
        self.run_main("20261207", self.ok(lambda t: t.replace("262.2", "262.1")), "--snapshot", "20261120")
        self.assertEqual(self.calls, [("20261120", True)])
        self.assertEqual(pinlib.get_field(self.src.read_text(), [], "snapshot"), "20261120")

    def test_dry_run_writes_nothing(self):
        self.run_main("20261207", self.ok(lambda t: t), "--dry-run")
        self.assertEqual(self.calls, [])

    def test_reads_the_pins(self):
        self.assertEqual(
            bump_opensuse.pins(OPENSUSE),
            {"kernel": "7.3.6-2-default", "systemd-boot": "262.2", "bcachefs": "1.39.7", "v4l2loopback": "0.15.4"},
        )

    def live(self, media, repomd):
        """live_snapshot() with these two answers from the server (None: unreachable)."""
        def get(url):
            body = media if url.endswith("/media") else repomd
            if body is None:
                raise urllib.error.URLError("unreachable")
            return body

        with mock.patch.object(bump_opensuse, "http_get", get), \
             mock.patch.object(bump_opensuse, "_today", lambda: datetime.date(2026, 12, 7)):
            return bump_opensuse.live_snapshot()

    def test_live_snapshot_from_media_file(self):
        self.assertEqual(self.live(b"openSUSE\nopenSUSE-20261203-0\n1\n", None), "20261203")

    def test_live_snapshot_from_revision_date(self):
        repomd = b"<repomd><revision>20261206</revision></repomd>"
        self.assertEqual(self.live(b"openSUSE BuildService\n", repomd), "20261206")

    def test_live_snapshot_from_revision_unix_timestamp(self):
        # The revision is a Unix timestamp on some mirrors; its first 8 digits
        # (17966330) used to be fed to strptime and blew up.
        ts = calendar.timegm((2026, 12, 6, 23, 59, 0))
        repomd = f"<repomd><revision>{ts}</revision></repomd>".encode()
        self.assertEqual(self.live(b"openSUSE BuildService\n", repomd), "20261206")

    def test_live_snapshot_never_returns_something_that_is_not_a_date(self):
        repomd = b"<repomd><revision>17966330</revision></repomd>"
        self.assertEqual(self.live(b"", repomd), "20261207")  # falls back to today
        self.assertEqual(self.live(None, None), "20261207")

    def test_latest_snapshot_skips_days_missing_from_history(self):
        with mock.patch.object(bump_opensuse, "live_snapshot", lambda: "20261203"), \
             mock.patch.object(bump_opensuse, "in_history", lambda s: s <= "20261201"):
            self.assertEqual(bump_opensuse.latest_snapshot(), "20261201")


if __name__ == "__main__":
    unittest.main()
