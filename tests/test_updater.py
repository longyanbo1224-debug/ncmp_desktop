"""桌面端更新安装的测试：安装程序地址、校验、手动打开安装向导。"""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app import updater


class SetupAssetUrlTest(unittest.TestCase):
    def test_setup_asset_url(self):
        url = updater.setup_asset_url("v1.2.10")
        self.assertEqual(
            url,
            f"https://github.com/{updater.GITHUB_REPO}/releases/download/"
            "v1.2.10/ncmp-setup.exe")

    def test_setup_asset_url_trims_whitespace(self):
        self.assertTrue(
            updater.setup_asset_url("  v1.2.10 ").endswith("/v1.2.10/ncmp-setup.exe"))


class ValidateSetupTest(unittest.TestCase):
    def _make(self, data):
        fd, path = tempfile.mkstemp(suffix=".exe")
        os.close(fd)
        self.addCleanup(lambda: os.path.exists(path) and os.unlink(path))
        with open(path, "wb") as fp:
            fp.write(data)
        return path

    def test_pe_file_with_enough_size_is_valid(self):
        path = self._make(b"MZ" + b"\0" * updater._MIN_SETUP_BYTES)
        self.assertTrue(updater.validate_setup(path))

    def test_tiny_or_non_pe_or_missing_is_invalid(self):
        self.assertFalse(updater.validate_setup(self._make(b"MZ")))  # 太小
        self.assertFalse(updater.validate_setup(
            self._make(b"<html>" + b"\0" * updater._MIN_SETUP_BYTES)))  # 不是 PE
        self.assertFalse(updater.validate_setup("/no/such/setup.exe"))


class LaunchInstallerTest(unittest.TestCase):
    def test_opens_interactive_wizard_without_silent_args(self):
        path = r"C:\tmp\ncmp-setup.exe"
        with mock.patch.object(updater.subprocess, "Popen") as popen:
            self.assertTrue(updater.launch_installer(path))
        cmd = popen.call_args.args[0]
        self.assertEqual(cmd, [path], "安装程序要直接打开向导，不能传静默参数")
        self.assertEqual(popen.call_args.kwargs["cwd"], tempfile.gettempdir())

    def test_spawn_error_returns_false(self):
        with mock.patch.object(updater.subprocess, "Popen", side_effect=OSError("no")):
            self.assertFalse(updater.launch_installer(r"C:\tmp\ncmp-setup.exe"))


class InnoScriptTest(unittest.TestCase):
    """installer/ncmp.iss 要和发布流程对得上。"""

    ISS = Path(__file__).resolve().parent.parent / "installer" / "ncmp.iss"

    def _script(self):
        return self.ISS.read_text(encoding="utf-8-sig")

    def test_script_exists_and_uses_build_define(self):
        script = self._script()
        self.assertIn("#ifndef AppVersion", script)
        self.assertIn("Source: \"..\\dist\\ncmp desktop\\*\"", script)
        self.assertIn("OutputBaseFilename=ncmp-setup", script)

    def test_script_is_interactive_only(self):
        script = self._script()
        self.assertNotIn("VERYSILENT", script)
        self.assertNotIn("NCMPUPDATE", script)


class PathTest(unittest.TestCase):
    def test_install_dir_is_str(self):
        self.assertIsInstance(updater.install_dir(), str)

    def test_not_frozen_when_running_from_source(self):
        self.assertFalse(updater.is_frozen())


if __name__ == "__main__":
    unittest.main()
