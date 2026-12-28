"""扫码登录工作线程：运行中点击「重新生成二维码」必须换一张新码。"""
import os
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtWidgets import QApplication
    _HAS_QT = True
except Exception:  # pragma: no cover
    _HAS_QT = False


@unittest.skipUnless(_HAS_QT, "PySide6 不可用")
class TestLoginWorkerRegen(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        from app.workers.login_worker import LoginWorker
        self.worker = LoginWorker()
        self.fake = FakeQr()
        self.worker._qr = self.fake
        self.images = []
        self.statuses = []
        self.worker.qr_ready.connect(self.images.append)
        self.worker.qr_status.connect(self.statuses.append)
        self.addCleanup(self._stop)

    def _stop(self):
        self.worker.cancel()
        if self.worker.isRunning():
            self.worker.wait(3000)

    def _pump(self, predicate, timeout=5.0):
        end = time.time() + timeout
        while time.time() < end:
            self.app.processEvents()
            if predicate():
                return True
            time.sleep(0.01)
        return False

    def test_regen_while_polling_emits_new_qr(self):
        self.worker.start_qr()
        self.assertTrue(self._pump(lambda: len(self.images) == 1),
                        "首张二维码没有发出")
        self.assertEqual(self.images[0], b"QR-1")

        # 模拟运行中点击「重新生成二维码」
        self.worker.start_qr()
        self.assertTrue(self._pump(lambda: len(self.images) == 2),
                        "重新生成后没有发出新二维码")
        self.assertEqual(self.images[1], b"QR-2")
        self.assertTrue(self.fake.polled)
        self.assertNotIn("旧码", self.fake.polled[-1])

    def test_cancel_stops_polling(self):
        self.worker.start_qr()
        self.assertTrue(self._pump(lambda: len(self.images) == 1))
        self.worker.cancel()
        self.assertTrue(self._pump(lambda: "已取消" in self.statuses))


class FakeQr:
    """不依赖网络的假扫码后端。"""
    available = True

    def __init__(self):
        self.n = 0
        self.polled = []

    def generate(self):
        self.n += 1
        return f"新码-{self.n}", f"QR-{self.n}".encode()

    def poll(self, unikey):
        self.polled.append(unikey)
        return 801, {}


if __name__ == "__main__":
    unittest.main()
