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


class SetupDownloadUrlsTest(unittest.TestCase):
    def test_mirror_first_then_direct_github(self):
        urls = updater.setup_download_urls("v1.3.0")
        self.assertEqual(len(urls), 2)
        self.assertNotIn("github.com", urls[0].split("?")[0].split("/")[2])
        self.assertTrue(urls[0].endswith(
            "/https://github.com/longyanbo1224-debug/ncmp_desktop/"
            "releases/download/v1.3.0/ncmp-setup.exe"))
        self.assertEqual(urls[1], updater.setup_asset_url("v1.3.0"))


class UpdateDownloadWorkerTest(unittest.TestCase):
    """下载器遇到镜像超时/返回网页时自动切下一个地址，并校验安装包。"""

    def setUp(self):
        from app.workers import update_download_worker as mod
        self.mod = mod
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dest = os.path.join(self.tmp.name, "ncmp-setup.exe")
        self.valid = b"MZ" + b"\0" * updater._MIN_SETUP_BYTES

    def _resp(self, data, content_type="application/octet-stream"):
        class Resp:
            def __init__(self, payload, ctype):
                self.payload, self.ctype = payload, ctype
                self.headers = {"Content-Length": str(len(payload)),
                                "Content-Type": ctype}
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def raise_for_status(self):
                pass
            def iter_content(self, chunk_size):
                for i in range(0, len(self.payload), chunk_size):
                    yield self.payload[i:i + chunk_size]
        return Resp(data, content_type)

    def _worker(self, urls):
        worker = self.mod.UpdateDownloadWorker(urls, self.dest)
        results = {"done": [], "failed": []}
        # 不启动线程，直接调 run() 测重试与校验逻辑
        worker.done.connect(lambda p: results["done"].append(p))
        worker.failed.connect(lambda m: results["failed"].append(m))
        return worker, results

    def test_falls_back_when_mirror_times_out(self):
        worker, results = self._worker(["https://mirror.test/a", "https://github.com/a"])
        calls = []
        def fake_get(url, **kw):
            calls.append(url)
            if len(calls) == 1:
                raise self.mod.requests.exceptions.ConnectTimeout("timed out")
            return self._resp(self.valid)
        with mock.patch.object(self.mod.requests, "get", side_effect=fake_get):
            worker.run()
        self.assertEqual(calls, ["https://mirror.test/a", "https://github.com/a"])
        self.assertEqual(results["done"], [self.dest])
        self.assertEqual(results["failed"], [])
        self.assertTrue(updater.validate_setup(self.dest))

    def test_rejects_html_page_and_uses_next_url(self):
        worker, results = self._worker(["https://mirror.test/a", "https://github.com/a"])
        responses = [self._resp(b"<!DOCTYPE html><html>landing</html>", "text/html"),
                     self._resp(self.valid)]
        with mock.patch.object(self.mod.requests, "get",
                               side_effect=lambda url, **kw: responses.pop(0)):
            worker.run()
        self.assertEqual(results["done"], [self.dest])
        self.assertEqual(results["failed"], [])
        self.assertFalse(os.path.exists(f"{self.dest}.part"))

    def test_reports_failure_when_all_urls_fail(self):
        worker, results = self._worker(["https://a.test/x", "https://b.test/x"])
        with mock.patch.object(self.mod.requests, "get",
                               side_effect=self.mod.requests.exceptions.ConnectTimeout("no")):
            worker.run()
        self.assertEqual(results["done"], [])
        self.assertEqual(len(results["failed"]), 1)
        self.assertIn("a.test", results["failed"][0])
        self.assertIn("b.test", results["failed"][0])


class ManualUpdateFlowTest(unittest.TestCase):
    """更新流程只下载 exe、交给用户手动安装，绝不自动替换或拉起安装程序。"""

    ROOT = Path(__file__).resolve().parent.parent

    def _main_window_source(self):
        return (self.ROOT / "app" / "ui" / "main_window.py").read_text(encoding="utf-8")

    def test_downloaded_setup_is_not_launched_or_applied(self):
        source = self._main_window_source()
        start = source.index("    def _on_update_downloaded(")
        end = source.index("    def _on_schedule_cloud_finished(", start)
        body = source[start:end]
        self.assertNotIn("launch_installer(", body, "下载完不能自动拉起安装程序")
        self.assertNotIn("quit_app", body, "下载完不能退出程序")
        self.assertNotIn("_force_quit", body, "下载完不能改退出行为")
        self.assertIn("打开所在文件夹", body)
        self.assertIn("手动双击", body)
        self.assertIn("zip", body, "要提示便携 zip 版手动复制替换")

    def test_update_dialog_only_promises_download(self):
        source = self._main_window_source()
        self.assertIn('yes="下载安装程序"', source)
        self.assertNotIn('yes="下载并安装"', source)
        self.assertNotIn("正在安装并重启", source)

    def test_setup_is_the_only_auto_download_asset(self):
        self.assertEqual(updater.SETUP_ASSET_NAME, "ncmp-setup.exe")
        self.assertIn(".zip", updater.DESKTOP_ASSET_NAME)
        self.assertIn(updater.DESKTOP_ASSET_NAME, updater.__doc__ or "")


class PathTest(unittest.TestCase):
    def test_install_dir_is_str(self):
        self.assertIsInstance(updater.install_dir(), str)

    def test_not_frozen_when_running_from_source(self):
        self.assertFalse(updater.is_frozen())


if __name__ == "__main__":
    unittest.main()
