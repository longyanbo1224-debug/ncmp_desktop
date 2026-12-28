"""桌面端自更新安装的测试：下载地址、安装包校验、替换脚本生成。"""
import os
import tempfile
import time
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
            4321, r"C:\tmp\ncmp.desktop.zip", r"C:\apps\ncmp desktop", "v1.3.0")
        self.assertIn("4321", script)
        self.assertIn(r"C:\tmp\ncmp.desktop.zip", script)
        self.assertIn(r"C:\apps\ncmp desktop", script)
        self.assertIn("v1.3.0", script)
        self.assertIn("Expand-Archive", script)

    def test_single_quotes_are_escaped(self):
        script = updater.build_install_script(1, r"C:\it's\x.zip", r"C:\dir's\x")
        self.assertIn("it''s", script)
        self.assertIn("dir''s", script)

    def test_script_leaves_install_dir_as_working_directory(self):
        """安装脚本不能把安装目录当工作目录：Windows 不允许重命名进程的当前目录。"""
        script = updater.build_install_script(1, r"C:\x.zip", r"C:\apps\ncmp desktop")
        self.assertIn("Set-Location -Path $env:TEMP", script)
        self.assertIn("[Environment]::CurrentDirectory = $env:TEMP", script)

    def test_failed_rename_stops_instead_of_moving_into_old_dir(self):
        """旧目录改名失败时必须中止，不能把新版塞进旧目录里再启动旧 exe。"""
        script = updater.build_install_script(1, r"C:\x.zip", r"C:\apps\ncmp desktop")
        self.assertIn("if (-not $renamed) { throw", script)
        # 失败分支：写结果、恢复旧目录、重新拉起旧版
        self.assertIn("Write-Result $false", script)
        self.assertIn("Rename-Item -Path $old -NewName $leaf", script)

    def test_script_writes_result_file(self):
        script = updater.build_install_script(1, r"C:\x.zip", r"C:\apps\ncmp desktop")
        self.assertIn("ncmp-update-result.json", script)
        self.assertIn("Write-Result $true", script)


class ConsumeResultTest(unittest.TestCase):
    def setUp(self):
        import json
        from unittest import mock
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
        self._write({"ok": False, "version": "v1.3.0", "error": "旧目录仍被占用"})
        result = updater.consume_result()
        self.assertFalse(result["ok"])
        self.assertIn("旧目录仍被占用", result["error"])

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
