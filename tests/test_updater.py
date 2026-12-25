"""桌面端自更新安装的测试：下载地址、安装包校验、替换脚本生成。"""
import os
import tempfile
import unittest
import zipfile
from pathlib import Path

from app import updater


class AssetUrlTest(unittest.TestCase):
    def test_desktop_asset_url(self):
        url = updater.desktop_asset_url("v1.2.10")
        self.assertEqual(
            url,
            f"https://github.com/{updater.GITHUB_REPO}/releases/download/"
            "v1.2.10/ncmp.desktop.zip")

    def test_desktop_asset_url_trims_whitespace(self):
        self.assertTrue(
            updater.desktop_asset_url("  v1.2.10 ").endswith(
                "/v1.2.10/ncmp.desktop.zip"))


class ValidatePackageTest(unittest.TestCase):
    def _make_zip(self, names):
        fd, path = tempfile.mkstemp(suffix=".zip")
        os.close(fd)
        self.addCleanup(lambda: os.path.exists(path) and os.unlink(path))
        with zipfile.ZipFile(path, "w") as zf:
            for name in names:
                zf.writestr(name, b"x")
        return path

    def test_package_with_exe_is_valid(self):
        path = self._make_zip(["ncmp desktop/ncmp desktop.exe",
                               "ncmp desktop/_internal/py.dll"])
        self.assertTrue(updater.validate_package(path))

    def test_package_without_exe_is_invalid(self):
        self.assertFalse(updater.validate_package(self._make_zip(["readme.txt"])))

    def test_corrupt_or_missing_is_invalid(self):
        self.assertFalse(updater.validate_package("/no/such/file.zip"))
        fd, path = tempfile.mkstemp(suffix=".zip")
        os.close(fd)
        self.addCleanup(lambda: os.path.exists(path) and os.unlink(path))
        Path(path).write_bytes(b"not a zip")
        self.assertFalse(updater.validate_package(path))


class InstallScriptTest(unittest.TestCase):
    def test_script_carries_pid_and_paths(self):
        script = updater.build_install_script(
            4321, r"C:\tmp\ncmp.desktop.zip", r"C:\apps\ncmp desktop")
        self.assertIn("4321", script)
        self.assertIn(r"C:\tmp\ncmp.desktop.zip", script)
        self.assertIn(r"C:\apps\ncmp desktop", script)
        self.assertIn("Expand-Archive", script)

    def test_single_quotes_are_escaped(self):
        script = updater.build_install_script(1, r"C:\it's\x.zip", r"C:\dir's\x")
        self.assertIn("it''s", script)
        self.assertIn("dir''s", script)


class PathTest(unittest.TestCase):
    def test_install_dir_is_str(self):
        self.assertIsInstance(updater.install_dir(), str)

    def test_not_frozen_when_running_from_source(self):
        self.assertFalse(updater.is_frozen())


if __name__ == "__main__":
    unittest.main()
