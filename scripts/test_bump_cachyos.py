"""Offline tests for scripts/bump_cachyos.py (network mocked)."""

import base64
import io
import os
import shutil
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import bump_cachyos as bc  # noqa: E402
import pinlib  # noqa: E402

SOURCES = (HERE / "fixtures/cachyos-sources.nix").read_text()


def package(name, version, depends=(), provides=()):
    return {
        "version": version,
        "filename": f"{name}-{version}-x86_64.pkg.tar.zst",
        "sha256": "ab" * 32,
        "depends": list(depends),
        "provides": list(provides),
    }


def database(version, **overrides):
    pk = {n: package(n, version) for n in bc.FAMILY}
    pk[bc.NVIDIA["open"]] = package(bc.NVIDIA["open"], version, depends=["nvidia-utils=595.58.03"])
    pk[bc.NVIDIA["proprietary"]] = package(bc.NVIDIA["proprietary"], version, depends=["nvidia-580xx-utils=580.126.18"])
    pk[bc.BOOT] = package(bc.BOOT, "262.3_1-1")
    pk[bc.KEY] = package(bc.KEY, "1-2")
    pk.update(overrides)
    return pk


def pinned_database():
    """A database that says exactly what the fixture pins."""
    def info(path, version=None):
        url = pinlib.get_field(SOURCES, path, "url")
        sri = pinlib.get_field(SOURCES, path, "hash")
        return {
            "version": version or pinlib.get_field(SOURCES, path, "version"),
            "filename": url.split("/")[-1],
            "sha256": base64.b64decode(sri.removeprefix("sha256-")).hex(),
            "depends": [],
            "provides": [],
        }

    cur = pinlib.get_field(SOURCES, ["kernel"], "pkgver")
    return {
        bc.KERNEL: info(["kernel", "pkg"], cur),
        f"{bc.KERNEL}-headers": info(["kernel", "headers"], cur),
        **{pkg: info(["kmods", name]) for name, pkg in bc.KMODS.items()},
        **{pkg: info(["nvidia", flavor]) for flavor, pkg in bc.NVIDIA.items()},
        bc.BOOT: info(["systemd-boot"]),
        bc.KEY: info(["signing-key"]),
    }


def rewrite_all(pk, upstream):
    text = bc.rewrite_kernel(SOURCES, pk, upstream)
    return bc.pin(bc.pin(text, ["systemd-boot"], pk[bc.BOOT]), ["signing-key"], pk[bc.KEY])


class Parsing(unittest.TestCase):
    DESC = "%NAME%\nlinux-cachyos-eac\n\n%VERSION%\n7.3.5-2\n\n%FILENAME%\nx.pkg.tar.zst\n\n%SHA256SUM%\n" + "cd" * 32 + "\n\n%DEPENDS%\nkmod\nnvidia-utils=595.58.03\n\n"

    def test_parse_desc(self):
        f = bc.parse_desc(self.DESC)
        self.assertEqual(f["NAME"], ["linux-cachyos-eac"])
        self.assertEqual(f["DEPENDS"], ["kmod", "nvidia-utils=595.58.03"])

    def test_read_packages_from_a_tar(self):
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w") as tar:
            data = self.DESC.encode()
            info = tarfile.TarInfo("linux-cachyos-eac-7.3.5-2/desc")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
        pk = bc.read_packages(buf.getvalue())
        self.assertEqual(pk["linux-cachyos-eac"]["version"], "7.3.5-2")
        self.assertEqual(bc.nvidia_driver_version(pk["linux-cachyos-eac"]), "595.58.03")

    def test_driver_version_forms(self):
        self.assertEqual(bc.nvidia_driver_version({"depends": ["nvidia-580xx-utils=580.126.18"], "provides": []}), "580.126.18")
        self.assertEqual(bc.nvidia_driver_version({"depends": [], "provides": ["nvidia-utils>=1"]}), "1")
        self.assertIsNone(bc.nvidia_driver_version({"depends": ["kmod"], "provides": []}))

    def test_version_order(self):
        self.assertTrue(bc.newer("7.3.5-3", "7.3.5-2"))
        self.assertTrue(bc.newer("7.3.10-1", "7.3.9-9"))
        self.assertTrue(bc.newer("7.4.0-1", "7.3.99-1"))
        self.assertFalse(bc.newer("7.3.5-2", "7.3.5-2"))
        self.assertFalse(bc.newer("7.3.4-9", "7.3.5-1"))
        self.assertEqual(bc.split_version("1:7.3.5-2"), ("7.3.5", "2"))
        self.assertTrue(bc.newer("7.4-1", "7.3.9-1"))  # a new major.minor has no ".0"
        self.assertTrue(bc.newer("7.4.1-1", "7.4-3"))
        self.assertTrue(bc.newer("262.3-1", "262.2_1-1"))
        self.assertTrue(bc.newer("262.2_2-1", "262.2_1-1"))


class Rewrite(unittest.TestCase):
    def test_rewrites_every_pin(self):
        new = rewrite_all(database("7.3.6-1"), "sha256-UPSTREAM=")
        g = lambda path, field: pinlib.get_field(new, path, field)
        self.assertEqual(g([], "release"), "cachyos-eac-7.3.6-1")
        self.assertEqual(g(["kernel"], "version"), "7.3.6")
        self.assertEqual(g(["kernel"], "pkgver"), "7.3.6-1")
        self.assertEqual(g(["kernel"], "modDirVersion"), "7.3.6-1-cachyos-eac")
        self.assertEqual(g(["kernel", "upstream"], "url"), "https://cdn.kernel.org/pub/linux/kernel/v7.x/linux-7.3.6.tar.xz")
        self.assertEqual(g(["kernel", "upstream"], "hash"), "sha256-UPSTREAM=")
        self.assertEqual(g(["kernel", "pkg"], "url"), "${repo}/linux-cachyos-eac-7.3.6-1-x86_64.pkg.tar.zst")
        self.assertEqual(g(["kmods", "zfs"], "version"), "7.3.6-1")
        self.assertEqual(g(["systemd-boot"], "version"), "262.3_1-1")
        self.assertEqual(bc.pins(new)["nvidia (open)"], "595.58.03")
        self.assertEqual(bc.pins(new)["nvidia (proprietary)"], "580.126.18")

    def test_without_upstream_hash_keeps_the_old_one(self):
        new = rewrite_all(database("7.3.6-1"), None)
        self.assertEqual(
            pinlib.get_field(new, ["kernel", "upstream"], "hash"),
            pinlib.get_field(SOURCES, ["kernel", "upstream"], "hash"),
        )

    def test_unknown_driver_version_goes_back_to_null(self):
        pk = database("7.3.6-1", **{bc.NVIDIA["open"]: package(bc.NVIDIA["open"], "7.3.6-1")})
        self.assertEqual(bc.pins(rewrite_all(pk, None))["nvidia (open)"], "unknown")


class BumpFlow(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.cwd = os.getcwd()
        os.chdir(self.tmp)
        self.addCleanup(os.chdir, self.cwd)
        self.dir = Path(self.tmp) / "pkgs/cachyos"
        self.dir.mkdir(parents=True)
        self.src = self.dir / "sources.nix"
        self.src.write_text(SOURCES)
        self.out = Path(self.tmp) / "out"

    def run_main(self, pk, upstream="sha256-UP="):
        env = {"GITHUB_OUTPUT": str(self.out)}
        with mock.patch.object(bc, "read_packages", lambda db: pk), \
             mock.patch.object(bc, "fetch_db", lambda: b""), \
             mock.patch.object(bc, "fetch_config", lambda *a: b"CONFIG_X=y\n"), \
             mock.patch.object(bc, "kernel_tarball_sri", lambda v: upstream), \
             mock.patch.dict(os.environ, env), \
             mock.patch.object(sys, "argv", ["bump", "--sources", str(self.src)]):
            return bc.main()

    def test_current_changes_nothing(self):
        self.run_main(pinned_database())
        self.assertEqual(self.src.read_text(), SOURCES)
        self.assertIn("changed=false", self.out.read_text())
        self.assertNotIn("todo=true", self.out.read_text())

    def test_never_downgrades(self):
        pk = database("7.3.4-9", **{bc.BOOT: package(bc.BOOT, "262.1-1"), bc.KEY: pinned_database()[bc.KEY]})
        self.run_main(pk)
        self.assertEqual(self.src.read_text(), SOURCES)

    def test_new_major_minor_is_pinned(self):
        self.run_main(database("7.4-1"))
        new = self.src.read_text()
        self.assertEqual(pinlib.get_field(new, ["kernel"], "version"), "7.4")
        self.assertEqual(pinlib.get_field(new, ["kernel"], "modDirVersion"), "7.4-1-cachyos-eac")
        self.assertEqual(pinlib.get_field(new, ["kernel", "upstream"], "url"), "https://cdn.kernel.org/pub/linux/kernel/v7.x/linux-7.4.tar.xz")

    def test_boot_moves_without_a_new_kernel(self):
        pk = pinned_database()
        pk[bc.BOOT] = package(bc.BOOT, "262.3-1")
        self.run_main(pk)
        new = self.src.read_text()
        self.assertEqual(pinlib.get_field(new, ["systemd-boot"], "version"), "262.3-1")
        self.assertEqual(pinlib.get_field(new, ["kernel"], "pkgver"), "7.3.5-2")
        self.assertIn("changed=true\ntitle=cachyos: systemd-boot 262.3-1", self.out.read_text())

    def test_rebuild_under_the_same_version_is_repinned(self):
        pk = pinned_database()
        pk[bc.BOOT]["sha256"] = "cd" * 32
        self.run_main(pk)
        self.assertIn(pinlib.hex_to_sri("cd" * 32), self.src.read_text())

    def test_stuck_kernel_does_not_hold_back_boot(self):
        pk = pinned_database()
        pk[bc.BOOT] = package(bc.BOOT, "262.3-1")
        pk[bc.KMODS["zfs"]] = package(bc.KMODS["zfs"], "7.3.4-1")
        self.run_main(pk)
        self.assertIn('version = "262.3-1";', self.src.read_text())
        self.assertIn("todo=true", self.out.read_text())
        self.assertIn("changed=true", self.out.read_text())

    def test_bump_writes_sources_config_and_summary(self):
        self.run_main(database("7.3.6-1"))
        self.assertIn('pkgver = "7.3.6-1";', self.src.read_text())
        self.assertEqual((self.dir / "kernel-config").read_text(), "CONFIG_X=y\n")
        self.assertTrue((self.dir / "kernel-modules.list").exists())
        self.assertIn("| kernel | `7.3.5-2` | `7.3.6-1` |", Path("bump-summary.md").read_text())
        self.assertIn("changed=true\ntitle=cachyos: linux-cachyos-eac 7.3.6-1", self.out.read_text())

    def test_mixed_versions_go_to_todo(self):
        pk = database("7.3.6-1", **{bc.KMODS["zfs"]: package(bc.KMODS["zfs"], "7.3.5-2")})
        self.run_main(pk)
        self.assertIn('pkgver = "7.3.5-2";', self.src.read_text())
        self.assertIn("different versions", Path("cachyos-todo.md").read_text())
        self.assertIn("todo=true", self.out.read_text())

    def test_missing_package_goes_to_todo(self):
        pk = database("7.3.6-1")
        del pk[bc.KEY]
        self.run_main(pk)
        self.assertIn(pinlib.get_field(SOURCES, ["signing-key"], "hash"), self.src.read_text())
        self.assertIn(bc.KEY, Path("cachyos-todo.md").read_text())

    def test_unreadable_config_goes_to_todo(self):
        def boom(*a):
            raise RuntimeError("hash mismatch")
        with mock.patch.object(bc, "fetch_config", boom):
            env = {"GITHUB_OUTPUT": str(self.out)}
            with mock.patch.object(bc, "read_packages", lambda db: database("7.3.6-1")), \
                 mock.patch.object(bc, "fetch_db", lambda: b""), \
                 mock.patch.dict(os.environ, env), \
                 mock.patch.object(sys, "argv", ["bump", "--sources", str(self.src)]):
                bc.main()
        self.assertIn('pkgver = "7.3.5-2";', self.src.read_text())
        self.assertIn("hash mismatch", Path("cachyos-todo.md").read_text())


if __name__ == "__main__":
    unittest.main()
