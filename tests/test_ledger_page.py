"""记录页口味曲线的数据口径。

用户报过「今天评了 20 首，曲线只有 10 首（4 分 3 首 + 3 分 7 首）」：
另外 10 首是服务端只给了 `completed`、没给 `score` 的曲目（例如另一台设备
评过），既不能归进档位，也不能让它们悄悄消失。
"""
import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtWidgets import QApplication
    _HAS_QT = True
except Exception:  # pragma: no cover - 无 Qt 环境时跳过
    _HAS_QT = False


@unittest.skipUnless(_HAS_QT, "PySide6 不可用")
class TestLedgerCurve(unittest.TestCase):
    app = None

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        from app.ui import theme
        theme.apply_theme(cls.app, "light")

    def _page_with(self, entries):
        from app.track_log import TrackLog
        import app.ui.pages.ledger_page as ledger_module

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        log = TrackLog(path=Path(tmp.name) / "track_log.json")
        for song, score in entries:
            log.record(song, score=score)
        original = ledger_module.TrackLog
        ledger_module.TrackLog = lambda: log
        try:
            return ledger_module.LedgerPage()
        finally:
            ledger_module.TrackLog = original

    def test_unscored_submissions_are_explained(self):
        """20 首提交、其中 10 首没有分数：曲线画有分数的 10 首，并写明另外 10 首。"""
        entries = [(f"有分{i}", "4" if i < 3 else "3") for i in range(10)]
        entries += [(f"无分{i}", "") for i in range(10)]
        page = self._page_with(entries)

        self.assertFalse(page._curve_box.isHidden())
        self.assertTrue(page._curve_empty.isHidden())
        self.assertEqual(page._curve_lay.count(), 5)
        self.assertIn("10 首", page._curve_hint.text())
        self.assertIn("没有分数", page._curve_hint.text())

    def test_all_unscored_does_not_claim_no_records(self):
        """有提交记录但一个分数都没有时，不能显示「还没有评分记录」。"""
        page = self._page_with([("无分一", ""), ("无分二", "")])

        self.assertTrue(page._curve_box.isHidden())
        self.assertFalse(page._curve_empty.isHidden())
        self.assertIn("2 首", page._curve_empty.text())
        self.assertNotIn("还没有评分记录", page._curve_empty.text())


    def _texts(self, page):
        from PySide6.QtWidgets import QLabel
        texts = []
        for i in range(page._settle_lay.count()):
            widget = page._settle_lay.itemAt(i).widget()
            labels = [widget] if isinstance(widget, QLabel) else widget.findChildren(QLabel)
            texts.extend(label.text() for label in labels if label is not None)
        return texts

    def test_settlement_uses_trial_progress_and_shows_both(self):
        """周结算核对读的是实验进度文件：累计在最前，旧日子明说无法核对。"""
        import json
        from unittest.mock import patch
        import app.ui.pages.ledger_page as ledger_module
        from core import trial_progress as tp
        from core.experiment import TRIAL_TAG, empty_trial

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        salt = "ab" * 16
        ref = lambda value: tp.fingerprint(bytes.fromhex(salt), value)  # noqa: E731
        ratings = {}
        for arm in (1, 2, 3, 4, 5):
            ratings[ref(arm)] = [ref(arm), arm, False, TRIAL_TAG]
            for n in range(3):
                key = arm * 100 + n
                ratings[ref(key)] = [ref(key), arm, True, TRIAL_TAG]
        old = {"2026-01-02": {"ratings": {ref(999): [ref(999), 3, False, TRIAL_TAG]},
                              "extra": 0, "observed": []}}
        days = {"2026-01-01": {"week": "9-4", "ratings": ratings, "extra": 0,
                               "observed": []}, **old}
        state = {"version": 1, "salt": salt, "owner": ref("42"), "days": days,
                 "weeks": {"9-4": {"evaluateCount": 20, "accurateCount": 0,
                                   "basicIntegral": 8, "accuracyIntegral": 0,
                                   "tracked": 20, "trial": empty_trial()}}}
        (Path(tmp.name) / "trial_progress.json").write_text(
            json.dumps(state), encoding="utf-8")

        with patch.dict(os.environ, {"NCMP_TRIAL_STATE_DIR": tmp.name}):
            worker = ledger_module._SettlementWorker()
            got = []
            worker.done.connect(got.append)
            worker.run()

        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["week"], "9-4")
        self.assertEqual(got[0]["unchecked"], 1)

        page = ledger_module.LedgerPage()
        page._render_settlement(got[0])
        texts = self._texts(page)
        cumulative = next(i for i, t in enumerate(texts) if "五档对照累计" in t)
        detail = next(i for i, t in enumerate(texts) if t == "上周明细")
        self.assertLess(cumulative, detail)
        self.assertIn("第 9 期第 4 周", page._settle_title.text())
        self.assertTrue(any("1 首没记周次，无法核对" in t for t in texts))
        self.assertTrue(any("五档随机对照" in t for t in texts[cumulative:]))

    def test_destroyed_page_does_not_run_pending_settlement_timer(self):
        """页面销毁后残留的定时回调不能再跑：会在死掉的页面上起 QThread，Qt 直接 abort。"""
        import gc
        import app.ui.pages.ledger_page as ledger_module

        page = ledger_module.LedgerPage()
        del page
        gc.collect()
        for _ in range(50):
            self.app.processEvents()

    def test_settlement_reads_default_trial_path(self):
        import app.ui.pages.ledger_page as ledger_module
        from unittest.mock import patch

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        page = ledger_module.LedgerPage()
        with patch.dict(os.environ, {"NCMP_TRIAL_STATE_DIR": tmp.name}):
            page._load_settlement()
        self.assertTrue(page._settle_box.isHidden())
        self.assertFalse(page._settle_empty.isHidden())


if __name__ == "__main__":
    unittest.main()
