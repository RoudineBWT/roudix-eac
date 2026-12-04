"""Offline tests for scripts/bump_cachyos.py (network mocked)."""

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


class Rewrite(unittest.TestCase):
    def test_rewrites_every_pin(self):
        new = bc.rewrite(SOURCES, database("7.3.6-1"), "sha256-UPSTREAM=")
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
        new = bc.rewrite(SOURCES, database("7.3.6-1"), None)
        self.assertEqual(
            pinlib.get_field(new, ["kernel", "upstream"], "hash"),
            pinlib.get_field(SOURCES, ["kernel", "upstream"], "hash"),
        )

    def test_unknown_driver_version_goes_back_to_null(self):
        pk = database("7.3.6-1", **{bc.NVIDIA["open"]: package(bc.NVIDIA["open"], "7.3.6-1")})
        self.assertEqual(bc.pins(bc.rewrite(SOURCES, pk, None))["nvidia (open)"], "unknown")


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
        self.run_main(database("7.3.5-2"))
        self.assertEqual(self.src.read_text(), SOURCES)
        self.assertIn("changed=false\ntodo=false", self.out.read_text())

    def test_never_downgrades(self):
        self.run_main(database("7.3.4-9"))
        self.assertEqual(self.src.read_text(), SOURCES)

    def test_bump_writes_sources_config_and_summary(self):
        self.run_main(database("7.3.6-1"))
        self.assertIn('pkgver = "7.3.6-1";', self.src.read_text())
        self.assertEqual((self.dir / "kernel-config").read_text(), "CONFIG_X=y\n")
        self.assertTrue((self.dir / "kernel-modules.list").exists())
        self.assertIn("| kernel | `7.3.5-2` | `7.3.6-1` |", Path("bump-summary.md").read_text())
        self.assertIn("changed=true\ntodo=false\ntitle=cachyos: linux-cachyos-eac 7.3.6-1", self.out.read_text())

    def test_mixed_versions_go_to_todo(self):
        pk = database("7.3.6-1", **{bc.KMODS["zfs"]: package(bc.KMODS["zfs"], "7.3.5-2")})
        self.run_main(pk)
        self.assertEqual(self.src.read_text(), SOURCES)
        self.assertIn("different versions", Path("cachyos-todo.md").read_text())
        self.assertIn("todo=true", self.out.read_text())

    def test_missing_package_goes_to_todo(self):
        pk = database("7.3.6-1")
        del pk[bc.KEY]
        self.run_main(pk)
        self.assertEqual(self.src.read_text(), SOURCES)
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
        self.assertEqual(self.src.read_text(), SOURCES)
        self.assertIn("hash mismatch", Path("cachyos-todo.md").read_text())


if __name__ == "__main__":
    unittest.main()
