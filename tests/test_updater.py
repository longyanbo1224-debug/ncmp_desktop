"""桌面端自更新安装的测试：安装程序地址、校验、静默安装参数与结果文件。"""
import os
import tempfile
import time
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


class InstallerArgsTest(unittest.TestCase):
    def test_silent_update_args(self):
        args = updater.installer_args()
        for flag in ("/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART",
                     "/CLOSEAPPLICATIONS", "/NCMPUPDATE=1"):
            self.assertIn(flag, args)
        self.assertFalse(any(a.startswith("/NCMPVERSION=") for a in args))

    def test_version_is_passed_through(self):
        self.assertIn("/NCMPVERSION=v1.3.0", updater.installer_args("v1.3.0"))


class LaunchInstallerTest(unittest.TestCase):
    def test_launches_setup_from_temp_dir(self):
        path = r"C:\tmp\ncmp-setup.exe"
        with mock.patch.object(updater.subprocess, "Popen") as popen:
            self.assertTrue(updater.launch_installer(path, version="v1.3.0"))
        cmd = popen.call_args.args[0]
        self.assertEqual(cmd[0], path)
        self.assertIn("/NCMPVERSION=v1.3.0", cmd)
        self.assertEqual(popen.call_args.kwargs["cwd"], tempfile.gettempdir())

    def test_spawn_error_returns_false(self):
        with mock.patch.object(updater.subprocess, "Popen", side_effect=OSError("no")):
            self.assertFalse(updater.launch_installer(r"C:\tmp\ncmp-setup.exe"))


class InnoScriptTest(unittest.TestCase):
    """installer/ncmp.iss 要和 updater 的参数、结果文件名对得上。"""

    ISS = Path(__file__).resolve().parent.parent / "installer" / "ncmp.iss"

    def _script(self):
        return self.ISS.read_text(encoding="utf-8-sig")

    def test_script_exists_and_uses_build_define(self):
        script = self._script()
        self.assertIn("#ifndef AppVersion", script)
        self.assertIn("Source: \"..\\dist\\ncmp desktop\\*\"", script)
        self.assertIn("OutputBaseFilename=ncmp-setup", script)

    def test_script_matches_updater_contract(self):
        script = self._script()
        self.assertIn("/NCMPUPDATE=", script)
        self.assertIn("/NCMPVERSION=", script)
        self.assertIn(updater.RESULT_NAME, script)

    def test_script_restarts_app_only_in_update_mode(self):
        script = self._script()
        self.assertIn("Check: IsSilentUpdate", script)
        self.assertIn("function IsSilentUpdate(): Boolean;", script)


class ConsumeResultTest(unittest.TestCase):
    def setUp(self):
        import json
        self.json = json
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, updater.RESULT_NAME)
        self.patch = mock.patch.object(updater, "result_path", return_value=self.path)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def _write(self, payload):
        Path(self.path).write_text(self.json.dumps(payload), encoding="utf-8")

    def test_reads_and_deletes_success_result(self):
        self._write({"ok": True, "version": "v1.3.0", "error": ""})
        result = updater.consume_result()
        self.assertTrue(result["ok"])
        self.assertEqual(result["version"], "v1.3.0")
        self.assertFalse(os.path.exists(self.path), "结果读一次就该删掉")
        self.assertIsNone(updater.consume_result())

    def test_reads_failure_result(self):
        self._write({"ok": False, "version": "v1.3.0", "error": "安装程序未能完成替换"})
        result = updater.consume_result()
        self.assertFalse(result["ok"])
        self.assertIn("安装程序未能完成替换", result["error"])

    def test_missing_or_broken_returns_none(self):
        self.assertIsNone(updater.consume_result())
        Path(self.path).write_text("{broken", encoding="utf-8")
        self.assertIsNone(updater.consume_result())

    def test_stale_result_is_ignored(self):
        self._write({"ok": True, "version": "v1.3.0", "error": ""})
        old = time.time() - updater._RESULT_TTL - 60
        os.utime(self.path, (old, old))
        self.assertIsNone(updater.consume_result())
        self.assertFalse(os.path.exists(self.path))


class PathTest(unittest.TestCase):
    def test_install_dir_is_str(self):
        self.assertIsInstance(updater.install_dir(), str)

    def test_not_frozen_when_running_from_source(self):
        self.assertFalse(updater.is_frozen())


if __name__ == "__main__":
    unittest.main()
