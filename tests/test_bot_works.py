"""bot 把曲目清单交给界面时的参数契约。

这里曾经把"合并后的列表"传进一个按 dict 取值的函数，异常被吞掉，
界面一行都没收到——用户看到的是"歌曲一首一首冒出来"。
"""
import unittest

from core.bot import MusicPartnerBot


class _Config:
    def get(self, key, default=None):
        return default


class _Logger:
    def __getattr__(self, name):
        return lambda *args, **kwargs: None


class _Ledger:
    def __init__(self):
        self.marked = []

    def mark(self, account, task_id, work_id, score):
        self.marked.append((account, task_id, str(work_id), score))


class TestEmitWorks(unittest.TestCase):
    def test_accepts_merged_list(self):
        received = []
        bot = MusicPartnerBot(_Config(), _Logger(), None, on_works=received.extend)
        bot._emit_works([
            {"work": {"name": "基础一"}, "completed": False},
            {"work": {"name": "额外一"}, "completed": True, "score": 4},
        ])
        self.assertEqual(len(received), 2)
        self.assertEqual(received[1]["work"]["name"], "额外一")

    def test_empty_input_is_fine(self):
        received = []
        bot = MusicPartnerBot(_Config(), _Logger(), None, on_works=received.extend)
        bot._emit_works(None)
        self.assertEqual(received, [])


class TestRememberCompleted(unittest.TestCase):
    def test_server_completed_works_go_into_ledger(self):
        """服务端已完成的（包括另一台设备评的）要记进账本，重跑不再提交。"""
        bot = MusicPartnerBot(_Config(), _Logger(), None)
        bot.ledger = _Ledger()
        bot.account_id = "user"

        bot._remember_completed("task", [
            {"work": {"id": 1}, "completed": True, "score": 4},
            {"work": {"id": 2}, "completed": False, "score": ""},
        ])

        self.assertEqual(bot.ledger.marked, [("user", "task", "1", "4")])


class _WarnLogger:
    def __init__(self):
        self.warnings = []

    def warning(self, message, *args, **kwargs):
        self.warnings.append(str(message))

    def __getattr__(self, name):
        return lambda *args, **kwargs: None


class TestSettlementWeek(unittest.TestCase):
    """当日记录要带上「期-周」；读不到只警告，不能拖垮当天的任务。"""

    def _bot(self):
        logger = _WarnLogger()
        bot = MusicPartnerBot(_Config(), logger, None)
        bot.account_id = "user"
        return bot, logger

    def test_valid_home_gives_week_and_is_cached(self):
        from unittest.mock import patch
        bot, _ = self._bot()
        home = {"integral": {"score": 1}, "period": 9, "week": 3}
        with patch("core.partner.PartnerReader") as reader:
            reader.return_value.read.return_value = home
            self.assertEqual(bot._settlement_week(), "9-3")
            self.assertEqual(bot._settlement_week(), "9-3")
        self.assertEqual(reader.return_value.read.call_count, 1)

    def test_read_failure_only_warns(self):
        from unittest.mock import patch
        bot, logger = self._bot()
        with patch("core.partner.PartnerReader") as reader:
            reader.return_value.read.side_effect = OSError("网络断了")
            self.assertIsNone(bot._settlement_week())
            self.assertIsNone(bot._settlement_week())
        self.assertEqual(len(logger.warnings), 1)
        self.assertIn("读取当前结算周次失败", logger.warnings[0])

    def test_missing_week_only_warns(self):
        from unittest.mock import patch
        bot, logger = self._bot()
        with patch("core.partner.PartnerReader") as reader:
            reader.return_value.read.return_value = {"integral": {}}
            self.assertIsNone(bot._settlement_week())
        self.assertEqual(logger.warnings, ["未读到当前结算周次，今日记录将无法参与周结算核对。"])

    def test_no_trial_file_skips_settlement(self):
        from unittest.mock import patch
        from core import trial_progress
        bot, _ = self._bot()
        with patch("core.partner.PartnerReader") as reader, \
                patch("core.settlement.update_weekly") as update, \
                patch.object(trial_progress, "default_path") as path:
            reader.return_value.read.return_value = {"integral": {}, "period": 9, "week": 3}
            path.return_value.exists.return_value = False
            bot._weekly_settlement()
        update.assert_not_called()


if __name__ == "__main__":
    unittest.main()
