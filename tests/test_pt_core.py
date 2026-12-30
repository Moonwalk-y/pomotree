"""Unit tests for pt_core: timer state machine + data integrity.

Run from the project root:
    .venv/Scripts/python.exe -m unittest discover -s tests -v

Every test runs against a throwaway temp DB — never the real data/pomotree.db,
and Obsidian auto-export / AI are disabled so nothing leaves the machine.
"""
import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pt_core  # noqa: E402


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = pt_core.DB(os.path.join(self.tmp.name, "test.db"))
        # keep tests offline & quiet: no vault writes, no AI calls
        self.db.save_settings({"obsidian_auto": False, "keyword_ai": False})

    def tearDown(self):
        self.db.conn.close()
        self.tmp.cleanup()

    def engine(self, **settings):
        if settings:
            self.db.save_settings(settings)
        return pt_core.TimerEngine(self.db, sound=False)

    def sessions(self):
        return self.db.q("SELECT * FROM sessions ORDER BY id")

    def notes(self):
        return self.db.q("SELECT * FROM topic_notes ORDER BY id")

    def add_subject(self, name):
        return self.db.add_subject(name)["id"]

    def add_session(self, subject_id=None, elapsed=1500, note=""):
        return self.db.add_session({
            "started_ts": time.time() - elapsed, "elapsed_sec": elapsed,
            "duration_sec": elapsed, "status": "completed",
            "subject_id": subject_id or self.db.default_subject_id, "note": note,
        })


class TestTimerStateMachine(Base):
    def test_start_pause_toggle(self):
        e = self.engine()
        self.assertEqual(e.status, "idle")
        e.start()
        self.assertEqual(e.status, "running")
        self.assertIsNotNone(e.end_at)
        e.pause()
        self.assertEqual(e.status, "paused")
        self.assertIsNone(e.end_at)
        self.assertGreater(e.remaining, 0)
        e.toggle()
        self.assertEqual(e.status, "running")
        e.toggle()
        self.assertEqual(e.status, "paused")

    def test_focus_complete_records_session_and_event(self):
        """Regression: _finish_phase used to raise NameError (finished=finished),
        so a completed pomodoro never emitted phase_done / played sound / persisted."""
        e = self.engine(focus_min=1)
        e.start()
        e._finish_phase(ended_at=time.time())
        rows = self.sessions()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["status"], "completed")
        self.assertEqual(rows[0]["elapsed_sec"], 60)
        self.assertEqual(e.mode, "short")
        self.assertEqual(e.cycle, 1)
        ev = [x for x in e.events if x["type"] == "phase_done"]
        self.assertEqual(len(ev), 1)
        self.assertEqual(ev[0]["finished"], "focus")
        self.assertEqual(ev[0]["duration"], 60)
        self.assertEqual(ev[0]["session_id"], rows[0]["id"])
        self.assertEqual(ev[0]["next"], "short")

    def test_long_break_every_n_cycles(self):
        e = self.engine(focus_min=1, long_every=2, auto_start_break=True)
        e.start(); e._finish_phase()          # focus 1 -> short (auto running)
        self.assertEqual(e.mode, "short")
        self.assertEqual(e.status, "running")
        e._finish_phase()                     # break done -> focus idle
        self.assertEqual(e.mode, "focus")
        e.start(); e._finish_phase()          # focus 2 -> long
        self.assertEqual(e.mode, "long")
        self.assertEqual(e.cycle, 2)
        self.assertEqual(len(self.sessions()), 2)  # breaks are not study sessions

    def test_skip_records_partial_focus(self):
        e = self.engine()
        e.start(); e.pause()
        e.remaining = e.duration - 300
        e.phase_started = time.time() - 300
        e.skip()
        rows = self.sessions()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["status"], "partial")
        self.assertEqual(rows[0]["elapsed_sec"], 300)
        self.assertEqual(e.mode, "short")
        self.assertEqual(e.cycle, 0)  # skipped focus does not count as a pomodoro

    def test_reset_discards_short_focus(self):
        e = self.engine()
        e.start(); e.pause()
        e.remaining = e.duration - 30  # < 60s threshold
        e.reset()
        self.assertEqual(self.sessions(), [])
        self.assertEqual(e.status, "idle")
        self.assertEqual(e.mode, "focus")

    def test_abandon_keeps_partial_and_clears_note(self):
        e = self.engine()
        e.set_context({"note": "TCP 拥塞控制"})
        e.start(); e.pause()
        e.remaining = e.duration - 300
        e.phase_started = time.time() - 300
        e.abandon()
        rows = self.sessions()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["status"], "partial")
        self.assertEqual(rows[0]["note"], "TCP 拥塞控制")
        self.assertEqual(e.ctx["note"], "")
        self.assertEqual(e.status, "idle")
        self.assertTrue(any(x["type"] == "abandoned" for x in e.events))

    def test_offline_restore_completes_expired_phase(self):
        """App was closed while a pomodoro ran out: on restart it must still be recorded."""
        self.db.kv_set("timer", {
            "mode": "focus", "status": "running", "duration": 1500, "remaining": 0,
            "end_at": time.time() - 10, "phase_started": time.time() - 1510,
            "cycle": 0, "ctx": {"subject_id": self.db.default_subject_id, "task_id": None, "note": ""},
            "ev_id": 0,
        })
        e = self.engine()
        rows = self.sessions()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["status"], "completed")
        self.assertEqual(rows[0]["elapsed_sec"], 1500)
        self.assertEqual(e.mode, "short")

    def test_set_context_tolerates_garbage_and_validates_ids(self):
        e = self.engine()
        e.set_context({"subject_id": "not-a-number"})
        self.assertEqual(e.ctx["subject_id"], self.db.default_subject_id)
        e.set_context({"subject_id": 99999})
        self.assertEqual(e.ctx["subject_id"], self.db.default_subject_id)
        e.set_context({"task_id": 99999})
        self.assertIsNone(e.ctx["task_id"])
        sid = self.add_subject("计算机网络")
        tid = self.db.add_task({"title": "第 4 章", "subject_id": sid})
        e.set_context({"task_id": tid})
        self.assertEqual(e.ctx["task_id"], tid)
        self.assertEqual(e.ctx["subject_id"], sid)  # task drags its subject along


class TestDataIntegrity(Base):
    def test_add_session_rejects_empty_and_unknown_ids(self):
        self.assertIsNone(self.db.add_session({"elapsed_sec": 0}))
        self.assertIsNone(self.db.add_session({"elapsed_sec": -5}))
        sid = self.add_session(subject_id=99999)
        row = self.db.q1("SELECT * FROM sessions WHERE id=?", (sid,))
        self.assertEqual(row["subject_id"], self.db.default_subject_id)
        sid2 = self.db.add_session({"elapsed_sec": 600, "task_id": 99999})
        self.assertIsNone(self.db.q1("SELECT * FROM sessions WHERE id=?", (sid2,))["task_id"])

    def test_update_session_moves_notes_to_new_subject(self):
        a = self.add_subject("软件工程")
        b = self.add_subject("阅读")
        sid = self.add_session(subject_id=a)
        nid = self.db.upsert_topic_note(a, "设计模式", "内容", source="ai", session_id=sid)
        self.db.update_session(sid, {"subject_id": b})
        n = self.db.get_topic_note_by_id(nid)
        self.assertEqual(n["subject_id"], b)
        # unknown subject falls back to 未分类 instead of dangling
        self.db.update_session(sid, {"subject_id": 99999})
        self.assertEqual(self.db.q1("SELECT subject_id FROM sessions WHERE id=?", (sid,))["subject_id"],
                         self.db.default_subject_id)

    def test_delete_session_removes_derived_notes_keeps_manual(self):
        sid = self.add_session()
        ai = self.db.upsert_topic_note(self.db.default_subject_id, "AI 篇", "x", source="ai", session_id=sid)
        manual = self.db.upsert_topic_note(self.db.default_subject_id, "手写篇", "y", source="manual", session_id=sid)
        self.db.delete_session(sid)
        self.assertIsNone(self.db.get_topic_note_by_id(ai))
        kept = self.db.get_topic_note_by_id(manual)
        self.assertIsNotNone(kept)
        self.assertIsNone(kept["session_id"])  # unlinked, not orphaned
        self.assertEqual(self.sessions(), [])

    def test_delete_subject_guard_and_move(self):
        a = self.add_subject("算法")
        sid = self.add_session(subject_id=a)
        tid = self.db.add_task({"title": "排序", "subject_id": a})
        nid = self.db.upsert_topic_note(a, "快排", "内容", source="ai", session_id=sid)
        with self.assertRaises(ValueError):
            self.db.delete_subject(a)  # has content -> needs force
        self.assertTrue(self.db.delete_subject(a, force=True))
        d = self.db.default_subject_id
        self.assertEqual(self.db.q1("SELECT subject_id FROM sessions WHERE id=?", (sid,))["subject_id"], d)
        self.assertEqual(self.db.q1("SELECT subject_id FROM tasks WHERE id=?", (tid,))["subject_id"], d)
        self.assertEqual(self.db.get_topic_note_by_id(nid)["subject_id"], d)
        # no ghost subject nodes in the tree
        valid = {s["id"] for s in self.db.list_subjects()}
        tree = self.db.knowledge_tree()
        self.assertTrue(all(c["sid"] in valid for c in tree["children"]))

    def test_delete_subject_notes_only_still_guarded(self):
        a = self.add_subject("英语")
        self.db.upsert_topic_note(a, "单词", "内容")
        with self.assertRaises(ValueError):
            self.db.delete_subject(a)

    def test_delete_subject_clash_keeps_newer_note(self):
        a = self.add_subject("临时")
        d = self.db.default_subject_id
        old = self.db.upsert_topic_note(d, "同一主题", "旧内容")
        new = self.db.upsert_topic_note(a, "同一主题", "新内容")
        self.db.x("UPDATE topic_notes SET updated_at='2026-01-01 00:00' WHERE id=?", (old,))
        self.db.x("UPDATE topic_notes SET updated_at='2026-12-01 00:00' WHERE id=?", (new,))
        self.db.delete_subject(a, force=True)
        rows = self.db.q("SELECT * FROM topic_notes WHERE norm=?", (pt_core.normalize("同一主题"),))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["content"], "新内容")
        self.assertEqual(rows[0]["subject_id"], d)

    def test_update_subject_rejects_duplicate_name(self):
        self.add_subject("计算机网络")
        b = self.add_subject("软件工程")
        with self.assertRaises(ValueError):
            self.db.update_subject(b, {"name": "计算机网络"})

    def test_default_subject_cannot_be_deleted_or_renamed(self):
        d = self.db.default_subject_id
        self.assertFalse(self.db.delete_subject(d, force=True))
        with self.assertRaises(ValueError):
            self.db.update_subject(d, {"name": "别的"})

    def test_settings_clamped(self):
        s = self.db.save_settings({"focus_min": 0, "short_min": 999, "long_every": 0,
                                   "daily_goal_min": 5, "sound_style": "bogus"})
        self.assertEqual(s["focus_min"], 1)
        self.assertEqual(s["short_min"], 180)
        self.assertEqual(s["long_every"], 1)
        self.assertEqual(s["daily_goal_min"], 10)
        self.assertEqual(s["sound_style"], "harp")

    def test_upsert_note_dedup_by_normalized_topic(self):
        d = self.db.default_subject_id
        n1 = self.db.upsert_topic_note(d, "TCP 拥塞控制", "一")
        n2 = self.db.upsert_topic_note(d, "tcp拥塞控制", "二")
        self.assertEqual(n1, n2)
        self.assertEqual(self.db.get_topic_note_by_id(n1)["content"], "二")

    def test_add_task_unknown_subject_falls_back(self):
        tid = self.db.add_task({"title": "x", "subject_id": 99999})
        self.assertEqual(self.db.q1("SELECT subject_id FROM tasks WHERE id=?", (tid,))["subject_id"],
                         self.db.default_subject_id)

    def test_stats_today_seconds_per_subject(self):
        a = self.add_subject("计网")
        b = self.add_subject("软工")
        self.add_session(subject_id=a, elapsed=1500)
        self.add_session(subject_id=a, elapsed=600)
        self.add_session(subject_id=b, elapsed=900)
        st = self.db.stats()
        by_id = {s["id"]: s for s in st["subjects"]}
        self.assertEqual(by_id[a]["today_sec"], 2100)
        self.assertEqual(by_id[b]["today_sec"], 900)
        self.assertEqual(st["today_sec"], 3000)


if __name__ == "__main__":
    unittest.main()