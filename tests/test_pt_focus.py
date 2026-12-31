"""M1 专注度监控单测：分类 / 报告聚合 / 收集器生命周期 / 引擎集成。
全部用假采样器 + 临时库，不触碰真实桌面与生产数据。"""
import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pt_focus
from pt_core import DB, TimerEngine


class FakeSampler:
    """按调用次数返回预设窗口；可中途切换。"""
    def __init__(self, script):
        self.script = list(script)
        self.i = 0

    def __call__(self):
        if self.i < len(self.script):
            item = self.script[self.i]
            self.i += 1
        else:
            item = self.script[-1] if self.script else {"app": "", "title": "", "pid": 0}
        if isinstance(item, str):
            return {"app": item, "title": "", "pid": 1}
        return item


class TestClassify(unittest.TestCase):
    def test_study_apps(self):
        self.assertEqual(pt_focus.classify("SumatraPDF.exe", "计算机网络.pdf"), "study")
        self.assertEqual(pt_focus.classify("Code.exe", "main.py — project"), "study")
        self.assertEqual(pt_focus.classify("Obsidian.exe", "笔记"), "study")

    def test_browser_default_study(self):
        self.assertEqual(pt_focus.classify("chrome.exe", "MDN Web Docs"), "study")
        self.assertEqual(pt_focus.classify("msedge.exe", "arxiv.org"), "study")

    def test_browser_drift_title(self):
        self.assertEqual(pt_focus.classify("chrome.exe", "哔哩哔哩_bilibili"), "drift")
        self.assertEqual(pt_focus.classify("msedge.exe", "YouTube - video"), "drift")
        self.assertEqual(pt_focus.classify("chrome.exe", "淘宝网首页"), "drift")

    def test_privacy(self):
        self.assertEqual(pt_focus.classify("QQ.exe", "QQ"), "privacy")
        self.assertEqual(pt_focus.classify("WeChat.exe", "微信"), "privacy")
        self.assertEqual(pt_focus.classify("chrome.exe", "网页微信"), "privacy")
        self.assertEqual(pt_focus.classify("OUTLOOK.EXE", "Inbox - Mail"), "privacy")

    def test_drift_apps(self):
        self.assertEqual(pt_focus.classify("steam.exe", "Steam"), "drift")
        self.assertEqual(pt_focus.classify("PotPlayer.exe", "movie.mkv"), "drift")

    def test_self_and_other(self):
        self.assertEqual(pt_focus.classify("pythonw.exe", "番茄树 PomoTree"), "other")
        self.assertEqual(pt_focus.classify("explorer.exe", "此电脑"), "other")
        self.assertEqual(pt_focus.classify("", ""), "other")
        self.assertEqual(pt_focus.classify("unknown.exe", "whatever"), "other")

    def test_privacy_beats_drift_keyword(self):
        # 标题同时含聊天与视频词时，隐私优先（不截屏）
        self.assertEqual(pt_focus.classify("WeChat.exe", "微信视频号"), "privacy")

    def test_study_content_not_misjudged(self):
        # 博弈论 / 邮件协议等学习内容不应被泛词误判为离题
        self.assertEqual(pt_focus.classify("SumatraPDF.exe", "Game Theory.pdf"), "study")
        self.assertEqual(pt_focus.classify("chrome.exe", "Game Theory - Wikipedia"), "study")


class TestBuildReport(unittest.TestCase):
    def _samples(self):
        T = 1000.0
        return [
            (T + 1, "SumatraPDF.exe", "计算机网络.pdf", "study"),
            (T + 2, "chrome.exe", "MDN", "study"),
            (T + 3, "chrome.exe", "bilibili", "drift"),
            (T + 4, "chrome.exe", "bilibili", "drift"),
            (T + 5, "QQ.exe", "微信", "privacy"),
        ]

    def test_aggregation(self):
        r = pt_focus.build_report(self._samples(), 300, {}, 1000, 1005, poll_sec=1)
        self.assertEqual(r["sample_count"], 5)
        self.assertEqual(r["tracked_sec"], 5)
        self.assertEqual(r["categories"]["study"], 2)
        self.assertEqual(r["categories"]["drift"], 2)
        self.assertEqual(r["categories"]["privacy"], 1)
        self.assertEqual(r["on_task_pct"], 40.0)
        self.assertEqual(r["drift_count"], 1)
        self.assertEqual(r["drifts"][0]["app"], "chrome.exe")
        self.assertEqual(r["drifts"][0]["sec"], 2)
        self.assertTrue(0 <= r["score"] <= 100)
        self.assertTrue(r["suggestions"])

    def test_empty(self):
        r = pt_focus.build_report([], 300, {}, 1000, 1005, poll_sec=5)
        self.assertEqual(r["sample_count"], 0)
        self.assertEqual(r["on_task_pct"], 0.0)
        self.assertEqual(r["score"], 0)
        self.assertEqual(r["drift_count"], 0)
        self.assertTrue(r["suggestions"])

    def test_all_study_high_score(self):
        T = 1000.0
        s = [(T + i, "SumatraPDF.exe", "pdf", "study") for i in range(1, 11)]
        r = pt_focus.build_report(s, 600, {}, T, T + 600, poll_sec=5)
        self.assertEqual(r["on_task_pct"], 100.0)
        self.assertEqual(r["drift_count"], 0)
        self.assertGreaterEqual(r["score"], 90)

    def test_drift_runs_split_by_app(self):
        T = 1000.0
        s = [
            (T + 1, "chrome.exe", "bilibili", "drift"),
            (T + 2, "steam.exe", "Steam", "drift"),
            (T + 3, "chrome.exe", "bilibili", "drift"),
        ]
        r = pt_focus.build_report(s, 180, {}, T, T + 180, poll_sec=1)
        self.assertEqual(r["drift_count"], 3)  # 不同应用/被隔开 -> 三段

    def test_privacy_titles_not_persisted(self):
        # L2：隐私/学习窗口标题不落库，只保留离题标题
        T = 1000.0
        s = [
            (T + 1, "QQ.exe", "女朋友 - 聊天窗口", "privacy"),
            (T + 2, "OUTLOOK.EXE", "工资条确认 - 邮件", "privacy"),
            (T + 3, "chrome.exe", "哔哩哔哩 - 视频", "drift"),
            (T + 4, "SumatraPDF.exe", "计算机网络.pdf", "study"),
        ]
        r = pt_focus.build_report(s, 60, {}, T, T + 60, poll_sec=1)
        by_app = {a["app"]: a for a in r["apps"]}
        self.assertEqual(by_app["QQ.exe"]["title_sample"], "")
        self.assertEqual(by_app["OUTLOOK.EXE"]["title_sample"], "")
        self.assertEqual(by_app["SumatraPDF.exe"]["title_sample"], "")
        self.assertEqual(by_app["chrome.exe"]["title_sample"], "哔哩哔哩 - 视频")
        blob = str(r)
        self.assertNotIn("女朋友", blob)
        self.assertNotIn("工资条", blob)


class TestMonitor(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = DB(os.path.join(self.tmp.name, "t.db"))

    def tearDown(self):
        self.db.conn.close()
        self.tmp.cleanup()

    def test_lifecycle(self):
        fake = FakeSampler(["SumatraPDF.exe", "chrome.exe", "chrome.exe"])
        mon = pt_focus.FocusMonitor(fake)
        T = 2000.0
        mon.begin(T, {})
        self.assertTrue(mon.active)
        mon.tick(T + 1, 1, {})
        mon.tick(T + 1.4, 1, {})   # 未到间隔，不采
        mon.tick(T + 2, 1, {})
        self.assertEqual(mon.sample_count, 2)
        mon.pause()
        mon.tick(T + 3, 1, {})     # 暂停不采
        self.assertEqual(mon.sample_count, 2)
        mon.resume(T, {})
        mon.tick(T + 4, 1, {})
        self.assertEqual(mon.sample_count, 3)
        sid = self.db.add_session({"elapsed_sec": 60, "status": "completed", "note": "x"})
        rep = mon.finalize(60, {}, T, T + 60, poll_sec=1)
        self.assertIsNotNone(rep)
        self.db.save_focus_report(sid, rep)
        self.assertFalse(mon.active)
        self.assertEqual(mon.sample_count, 0)
        got = self.db.get_focus_report(sid)
        self.assertEqual(got["sample_count"], 3)

    def test_start_phase_new_vs_resume(self):
        mon = pt_focus.FocusMonitor(FakeSampler(["Code.exe"]))
        mon.begin(100.0, {})
        mon.tick(101, 1, {})
        mon.start_phase(100.0, {})   # 同阶段 -> 保留
        self.assertEqual(mon.sample_count, 1)
        mon.start_phase(200.0, {})   # 新阶段 -> 清空
        self.assertEqual(mon.sample_count, 0)

    def test_finalize_empty_returns_none(self):
        mon = pt_focus.FocusMonitor(FakeSampler(["Code.exe"]))
        mon.begin(100.0, {})   # 未采样
        self.assertIsNone(mon.finalize(60, {}, 100, 160))


class TestEngineIntegration(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = DB(os.path.join(self.tmp.name, "t.db"))

    def tearDown(self):
        self.db.conn.close()
        self.tmp.cleanup()

    def test_finish_creates_report(self):
        script = [
            {"app": "SumatraPDF.exe", "title": "计算机网络.pdf", "pid": 1},
            {"app": "chrome.exe", "title": "MDN", "pid": 2},
            {"app": "chrome.exe", "title": "哔哩哔哩", "pid": 2},
            {"app": "QQ.exe", "title": "QQ", "pid": 3},
        ]
        eng = TimerEngine(self.db, sound=False, sampler=FakeSampler(script))
        # 关掉自动采样，避免后台 _loop 线程干扰；手动喂样本（sample_count>0 仍会出报告）
        eng.settings["focus_monitor"] = False
        eng.settings["focus_poll_sec"] = 1   # 报告按此加权，与手动采样间隔一致
        T = time.time()
        eng.focus.begin(T, eng.ctx)
        for i in range(4):
            eng.focus.tick(T + i + 1, 1, eng.ctx)
        self.assertEqual(eng.focus.sample_count, 4)
        eng.mode = "focus"
        eng.duration = 4
        eng.remaining = 0.0
        eng.phase_started = T
        eng.status = "running"
        eng.end_at = time.time() + 3600   # 防止后台 loop 抢先结算
        eng._finish_phase(ended_at=T + 4)
        row = self.db.q1("SELECT id FROM sessions ORDER BY id DESC LIMIT 1")
        self.assertIsNotNone(row)
        rep = self.db.get_focus_report(row["id"])
        self.assertIsNotNone(rep)
        self.assertEqual(rep["sample_count"], 4)
        self.assertEqual(rep["categories"]["study"], 2)
        self.assertEqual(rep["categories"]["drift"], 1)
        self.assertEqual(rep["categories"]["privacy"], 1)
        self.assertEqual(rep["drift_count"], 1)
        self.assertEqual(rep["on_task_pct"], 50.0)

    def test_no_monitor_no_report(self):
        eng = TimerEngine(self.db, sound=False, sampler=FakeSampler(["Code.exe"]))
        eng.settings["focus_monitor"] = False
        T = time.time()
        eng.mode = "focus"
        eng.duration = 4
        eng.phase_started = T
        eng.status = "running"
        eng.end_at = time.time() + 3600
        eng._finish_phase(ended_at=T + 4)
        row = self.db.q1("SELECT id FROM sessions ORDER BY id DESC LIMIT 1")
        self.assertIsNone(self.db.get_focus_report(row["id"]))

    def test_delete_session_cascades_report(self):
        sid = self.db.add_session({"elapsed_sec": 60, "status": "completed", "note": "x"})
        self.db.save_focus_report(sid, pt_focus.build_report([], 60, {}, 1, 2))
        self.assertIsNotNone(self.db.get_focus_report(sid))
        self.db.delete_session(sid)
        self.assertIsNone(self.db.get_focus_report(sid))

    def test_enabled_but_no_samples_no_report(self):
        # 开了监控但采样器始终拿不到窗口 -> 不写误导性的 0 分报告
        eng = TimerEngine(self.db, sound=False, sampler=lambda: None)
        eng.settings["focus_monitor"] = True
        eng.settings["focus_poll_sec"] = 1
        T = time.time()
        eng.focus.begin(T, eng.ctx)
        for i in range(5):
            eng.focus.tick(T + i + 1, 1, eng.ctx)
        self.assertEqual(eng.focus.sample_count, 0)
        eng.mode = "focus"
        eng.duration = 4
        eng.phase_started = T
        eng.status = "running"
        eng.end_at = time.time() + 3600
        eng._finish_phase(ended_at=T + 4)
        row = self.db.q1("SELECT id FROM sessions ORDER BY id DESC LIMIT 1")
        self.assertIsNone(self.db.get_focus_report(row["id"]))

    def test_pause_resume_keeps_samples(self):
        # L1：引擎级 暂停->续跑 必须保留已采样本（resume 经引擎可达）
        eng = TimerEngine(self.db, sound=False, sampler=FakeSampler(["SumatraPDF.exe"]))
        eng.settings["focus_monitor"] = False   # 关自动采样，手动控制
        eng.settings["focus_poll_sec"] = 1
        eng.start()                             # idle -> running
        T = eng.phase_started
        eng.focus.tick(T + 1, 1, eng.ctx)
        eng.focus.tick(T + 2, 1, eng.ctx)
        self.assertEqual(eng.focus.sample_count, 2)
        eng.pause()
        eng.focus.tick(T + 3, 1, eng.ctx)        # 暂停不采
        self.assertEqual(eng.focus.sample_count, 2)
        eng.start()                             # paused -> running：保留样本
        self.assertEqual(eng.focus.sample_count, 2)
        eng.focus.tick(T + 100, 1, eng.ctx)      # 续跑后恢复采样
        self.assertEqual(eng.focus.sample_count, 3)

    def test_mid_session_poll_change_weights(self):
        # L4：按各样本采样时的间隔加权，中途改 poll_sec 不失真
        eng = TimerEngine(self.db, sound=False, sampler=FakeSampler(["SumatraPDF.exe"]))
        eng.settings["focus_monitor"] = False
        T = time.time()
        eng.focus.begin(T, eng.ctx)
        for i in range(3):
            eng.focus.tick(T + i + 1, 1, eng.ctx)        # 3 样本 @1s
        for i in range(3):
            eng.focus.tick(T + 10 + i * 5, 5, eng.ctx)   # 3 样本 @5s
        self.assertEqual(eng.focus.sample_count, 6)
        rep = eng.focus.finalize(60, {}, T, T + 60, poll_sec=5)  # 结算时当前设置=5
        self.assertEqual(rep["tracked_sec"], 18)         # 3*1 + 3*5，而非 6*5=30

    def test_report_non_dict_guard(self):
        # L5：report_json 为非 dict（库损坏）时 get_focus_report 不抛 TypeError
        sid = self.db.add_session({"elapsed_sec": 60, "status": "completed", "note": "x"})
        self.db.conn.execute("INSERT INTO focus_reports(session_id, report_json) VALUES(?,?)",
                             (sid, "[1, 2, 3]"))
        self.db.conn.commit()
        got = self.db.get_focus_report(sid)
        self.assertIsInstance(got, dict)
        self.assertEqual(got["session_id"], sid)

    def test_monitoring_flag_with_sampler(self):
        # 开监控 + 有采样器 + running -> 指示器 True；暂停 -> False（state() 不得抛 AttributeError）
        eng = TimerEngine(self.db, sound=False, sampler=FakeSampler(["Code.exe"]))
        eng.settings["focus_monitor"] = True
        eng.settings["focus_poll_sec"] = 1
        eng.start()
        self.assertTrue(eng.state()["monitoring"])
        eng.pause()
        self.assertFalse(eng.state()["monitoring"])

    def test_monitoring_flag_no_sampler(self):
        # 无采样器（非 Windows/注入 None）即便开监控也不显示「监控中」
        eng = TimerEngine(self.db, sound=False, sampler=None)
        eng.settings["focus_monitor"] = True
        eng.start()
        self.assertFalse(eng.state()["monitoring"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
