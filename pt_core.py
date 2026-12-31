# -*- coding: utf-8 -*-
"""PomoTree core — SQLite store, pomodoro timer engine, note -> knowledge parsing,
stats aggregation and optional AI note organisation.

Everything in here is UI-independent so it can be unit-tested from the CLI.
"""
from __future__ import annotations

import datetime as _dt
import json
import os
import re
import socket
import sqlite3
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from typing import Any, Optional

import pt_focus

APP_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.environ.get("POMOTREE_DATA") or os.path.join(APP_DIR, "data")
DB_PATH = os.path.join(DATA_DIR, "pomotree.db")

SUBJECT_COLORS = ["#ff6a4d", "#5b9dff", "#3ddc97", "#a78bfa", "#ffb347",
                  "#f472b6", "#38bdf8", "#a3e635", "#fb7185", "#facc15",
                  "#2dd4bf", "#c084fc"]
DEFAULT_SUBJECT = "未分类"
DEFAULT_SUBJECT_COLOR = "#8b93a7"

DEFAULT_SETTINGS: dict[str, Any] = {
    "focus_min": 25,
    "short_min": 5,
    "long_min": 15,
    "long_every": 4,
    "auto_start_break": True,
    "auto_start_focus": False,
    "sound": True,
    "sound_style": "harp",
    "notify": True,
    "float_enabled": True,
    "theme": "dark",
    "daily_goal_min": 120,
    "hotkey_enabled": True,
    "obsidian_vault": "",
    "obsidian_folder": "",
    "obsidian_auto": True,
    "keyword_ai": True,
    "ai_enabled": True,
    "ai_base": "https://api.deepseek.com",
    "ai_model": "deepseek-chat",
    "ai_key_env": "DEEPSEEK_API_KEY",
    "ai_thinking": False,
    "focus_monitor": False,
    "focus_poll_sec": 5,
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS kv (
    key TEXT PRIMARY KEY,
    value TEXT
);
CREATE TABLE IF NOT EXISTS subjects (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    color TEXT NOT NULL,
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS goals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    note TEXT DEFAULT '',
    deadline TEXT,
    done INTEGER DEFAULT 0,
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    subject_id INTEGER,
    goal_id INTEGER,
    est_pomos INTEGER DEFAULT 1,
    status TEXT DEFAULT 'open',
    due_date TEXT,
    note TEXT DEFAULT '',
    created_at TEXT,
    completed_at TEXT
);
CREATE TABLE IF NOT EXISTS sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    date TEXT,
    started_at TEXT,
    ended_at TEXT,
    duration_sec INTEGER DEFAULT 0,
    elapsed_sec INTEGER DEFAULT 0,
    mode TEXT DEFAULT 'focus',
    status TEXT DEFAULT 'completed',
    subject_id INTEGER,
    task_id INTEGER,
    note TEXT DEFAULT '',
    keywords TEXT DEFAULT '',
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS knowledge_points (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    subject_id INTEGER,
    topic TEXT,
    text TEXT,
    norm TEXT,
    source TEXT DEFAULT 'note',
    created_at TEXT,
    date TEXT,
    hits INTEGER DEFAULT 1,
    mastered INTEGER DEFAULT 0,
    reviews INTEGER DEFAULT 0,
    last_review_at TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_kp_norm ON knowledge_points(subject_id, norm);
CREATE TABLE IF NOT EXISTS knowledge_links (
    session_id INTEGER,
    point_id INTEGER,
    UNIQUE(session_id, point_id)
);
CREATE TABLE IF NOT EXISTS topic_notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    subject_id INTEGER NOT NULL,
    topic TEXT NOT NULL,
    norm TEXT NOT NULL,
    content TEXT DEFAULT '',
    source TEXT DEFAULT 'ai',
    session_id INTEGER,
    created_at TEXT,
    updated_at TEXT,
    UNIQUE(subject_id, norm)
);
CREATE INDEX IF NOT EXISTS idx_sessions_date ON sessions(date);
CREATE TABLE IF NOT EXISTS focus_reports (
    session_id INTEGER PRIMARY KEY,
    on_task_pct REAL DEFAULT 0,
    score INTEGER DEFAULT 0,
    drift_count INTEGER DEFAULT 0,
    tracked_sec INTEGER DEFAULT 0,
    duration_sec INTEGER DEFAULT 0,
    report_json TEXT DEFAULT '',
    created_at TEXT
);
"""


def now_str(ts: Optional[float] = None) -> str:
    return _dt.datetime.fromtimestamp(ts if ts is not None else time.time()).strftime("%Y-%m-%d %H:%M:%S")


def date_of(ts: float) -> str:
    return _dt.datetime.fromtimestamp(ts).strftime("%Y-%m-%d")


def _today() -> _dt.date:
    return _dt.date.today()


# ---------------------------------------------------------------------------
# small helpers exposed as API
# ---------------------------------------------------------------------------

BULLET_RE = re.compile(r"^\s*(?:[-*•·—–]+|\d+\s*[.、)）]|[（(]\d+[)）])\s*")
HEAD_RE = re.compile(r"^\s*#{1,4}\s*(.+?)\s*$")
TOPIC_ONLY_RE = re.compile(r"^\s*[【\[](.{1,24})[】\]]\s*[:：]?\s*$")
INLINE_TAG_RE = re.compile(r"(?:^|\s)#([^\s#]+)")
FILLER = {"复盘", "总结", "完成", "学完", "ok", "好的", "打卡", "todo", "待办", "笔记", "学习"}


def clean_point(s: str) -> str:
    s = s.strip()
    s = re.sub(r"\*\*(.+?)\*\*", r"\1", s)
    s = re.sub(r"`(.+?)`", r"\1", s)
    s = re.sub(r"^\s*[（(]?\d+[)）.、]\s*", "", s)
    return s.strip(" \t。.;；,，、!！")


def normalize(s: str) -> str:
    return re.sub(r"[\s\W_]+", "", s.lower())


def parse_note(note: str, default_topic: str = "要点") -> list[tuple[str, str]]:
    """Parse a free-form study note into (topic, point) tuples.

    Format hints (all optional):
      # 传输层          -> switching topic
      【拥塞控制】       -> switching topic
      流量控制：         -> switching topic
      - 三次握手：SYN ... -> bullet point
      other text       -> split into sentences
    """
    out: list[tuple[str, str]] = []
    topic = (default_topic or "要点").strip()[:28] or "要点"
    seen: set[str] = set()
    if not note:
        return out
    for raw in str(note).replace("\r", "").split("\n"):
        line = raw.strip()
        if not line:
            continue
        m = HEAD_RE.match(line)
        if m:
            t = clean_point(m.group(1))[:28]
            if t:
                topic = t
            continue
        m = TOPIC_ONLY_RE.match(line)
        if m:
            t = clean_point(m.group(1))[:28]
            if t:
                topic = t
            continue
        bullet = bool(BULLET_RE.match(line))
        if not bullet and len(line) <= 22 and re.search(r"[:：]$", line):
            t = clean_point(re.sub(r"[:：]$", "", line))[:28]
            if t:
                topic = t
            continue
        text = BULLET_RE.sub("", line)
        text = INLINE_TAG_RE.sub(" ", text).strip()
        parts = [text] if bullet else re.split(r"(?<=[。；;!！?？])", text)
        for p in parts:
            p = clean_point(p)
            if not p:
                continue
            norm = normalize(p)
            if len(norm) < 2 or norm in FILLER or norm in seen:
                continue
            if len(p) > 64:
                p = p[:62] + "…"
            seen.add(norm)
            out.append((topic, p))
    return out


# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------

class DB:
    def __init__(self, path: str = DB_PATH):
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self.path = path
        self.lock = threading.RLock()
        self.conn = sqlite3.connect(path, check_same_thread=False, timeout=15)
        self.conn.row_factory = sqlite3.Row
        with self.lock:
            self.conn.executescript(SCHEMA)
            cols = [r[1] for r in self.conn.execute("PRAGMA table_info(sessions)").fetchall()]
            if "keywords" not in cols:
                self.conn.execute("ALTER TABLE sessions ADD COLUMN keywords TEXT DEFAULT ''")
            # AI note generation state for a session: '' = not generated, 'running', 'done', 'error', 'skipped'
            if "ai_state" not in cols:
                self.conn.execute("ALTER TABLE sessions ADD COLUMN ai_state TEXT DEFAULT ''")
            if "ai_error" not in cols:
                self.conn.execute("ALTER TABLE sessions ADD COLUMN ai_error TEXT DEFAULT ''")
            self.conn.commit()
            row = self.conn.execute("SELECT id FROM subjects WHERE name=?", (DEFAULT_SUBJECT,)).fetchone()
            if row is None:
                cur = self.conn.execute(
                    "INSERT INTO subjects(name, color, created_at) VALUES(?,?,?)",
                    (DEFAULT_SUBJECT, DEFAULT_SUBJECT_COLOR, now_str()),
                )
                self.conn.commit()
                self.default_subject_id = cur.lastrowid
            else:
                self.default_subject_id = row["id"]

    # -- low level ---------------------------------------------------------
    def q(self, sql: str, args: tuple = ()) -> list[dict]:
        with self.lock:
            return [dict(r) for r in self.conn.execute(sql, args).fetchall()]

    def q1(self, sql: str, args: tuple = ()) -> Optional[dict]:
        rows = self.q(sql, args)
        return rows[0] if rows else None

    def x(self, sql: str, args: tuple = ()) -> int:
        with self.lock:
            cur = self.conn.execute(sql, args)
            self.conn.commit()
            return cur.lastrowid

    # -- kv ----------------------------------------------------------------
    def kv_get(self, key: str, default: Any = None) -> Any:
        row = self.q1("SELECT value FROM kv WHERE key=?", (key,))
        if not row:
            return default
        try:
            return json.loads(row["value"])
        except Exception:
            return default

    def kv_set(self, key: str, value: Any) -> None:
        self.x(
            "INSERT INTO kv(key, value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, json.dumps(value, ensure_ascii=False)),
        )

    # -- settings ----------------------------------------------------------
    def get_settings(self) -> dict:
        s = dict(DEFAULT_SETTINGS)
        stored = self.kv_get("settings", {}) or {}
        if isinstance(stored, dict):
            s.update({k: v for k, v in stored.items() if k in DEFAULT_SETTINGS})
        return s

    def save_settings(self, patch: dict) -> dict:
        s = self.get_settings()
        for k, v in (patch or {}).items():
            if k not in DEFAULT_SETTINGS:
                continue
            if isinstance(DEFAULT_SETTINGS[k], bool):
                v = bool(v)
            elif isinstance(DEFAULT_SETTINGS[k], int):
                try:
                    v = int(v)
                except Exception:
                    continue
                if k in ("focus_min", "short_min", "long_min"):
                    v = max(1, min(180, v))
                if k == "long_every":
                    v = max(1, min(12, v))
                if k == "daily_goal_min":
                    v = max(10, min(900, v))
                if k == "focus_poll_sec":
                    v = max(2, min(60, v))
            elif k == "sound_style":
                v = v if v in SOUND_STYLES else "harp"
            s[k] = v
        self.kv_set("settings", s)
        return s

    # -- subjects ----------------------------------------------------------
    def list_subjects(self) -> list[dict]:
        return self.q("SELECT * FROM subjects ORDER BY CASE WHEN name=? THEN 0 ELSE 1 END, id", (DEFAULT_SUBJECT,))

    def add_subject(self, name: str, color: Optional[str] = None) -> dict:
        name = (name or "").strip()[:24]
        if not name:
            raise ValueError("name required")
        existing = self.q1("SELECT * FROM subjects WHERE name=?", (name,))
        if existing:
            return existing
        if not color:
            used = {r["color"] for r in self.q("SELECT color FROM subjects")}
            color = next((c for c in SUBJECT_COLORS if c not in used), SUBJECT_COLORS[len(used) % len(SUBJECT_COLORS)])
        sid = self.x("INSERT INTO subjects(name, color, created_at) VALUES(?,?,?)", (name, color, now_str()))
        return self.q1("SELECT * FROM subjects WHERE id=?", (sid,))

    def update_subject(self, sid: int, patch: dict) -> Optional[dict]:
        row = self.q1("SELECT * FROM subjects WHERE id=?", (sid,))
        if not row:
            return None
        name = (patch.get("name") or row["name"]).strip()[:24]
        color = patch.get("color") or row["color"]
        if row["name"] == DEFAULT_SUBJECT and name != DEFAULT_SUBJECT:
            raise ValueError("默认分类不能改名")
        if self.q1("SELECT id FROM subjects WHERE name=? AND id!=?", (name, sid)):
            raise ValueError("已存在同名分类")
        self.x("UPDATE subjects SET name=?, color=? WHERE id=?", (name, color, sid))
        return self.q1("SELECT * FROM subjects WHERE id=?", (sid,))

    def delete_subject(self, sid: int, force: bool = False) -> bool:
        row = self.q1("SELECT * FROM subjects WHERE id=?", (sid,))
        if not row or row["name"] == DEFAULT_SUBJECT:
            return False
        used = self.q1("SELECT COUNT(*) AS n FROM sessions WHERE subject_id=?", (sid,))["n"]
        kp = self.q1("SELECT COUNT(*) AS n FROM knowledge_points WHERE subject_id=?", (sid,))["n"]
        notes = self.q1("SELECT COUNT(*) AS n FROM topic_notes WHERE subject_id=?", (sid,))["n"]
        if not force and (used or kp or notes):
            raise ValueError("该分类下还有记录、知识点或笔记，确认后可强制删除（内容会归入未分类）")
        default = self.default_subject_id
        self.x("UPDATE sessions SET subject_id=? WHERE subject_id=?", (default, sid))
        self.x("DELETE FROM knowledge_links WHERE point_id IN (SELECT id FROM knowledge_points WHERE subject_id=?)", (sid,))
        self.x("DELETE FROM knowledge_points WHERE subject_id=?", (sid,))
        self.x("UPDATE tasks SET subject_id=? WHERE subject_id=?", (default, sid))
        # move topic notes to 未分类; on a name clash keep the more recently updated one
        for n in self.q("SELECT * FROM topic_notes WHERE subject_id=?", (sid,)):
            clash = self.q1("SELECT * FROM topic_notes WHERE subject_id=? AND norm=?", (default, n["norm"]))
            if not clash:
                self.x("UPDATE topic_notes SET subject_id=? WHERE id=?", (default, n["id"]))
            elif (n["updated_at"] or "") > (clash["updated_at"] or ""):
                self.x("DELETE FROM topic_notes WHERE id=?", (clash["id"],))
                self.x("UPDATE topic_notes SET subject_id=? WHERE id=?", (default, n["id"]))
            else:
                self.x("DELETE FROM topic_notes WHERE id=?", (n["id"],))
        self.x("DELETE FROM subjects WHERE id=?", (sid,))
        return True

    # -- goals -------------------------------------------------------------
    def list_goals(self) -> list[dict]:
        goals = self.q("SELECT * FROM goals ORDER BY done ASC, (deadline IS NULL), deadline ASC, id DESC")
        tasks = self.q("SELECT id, goal_id, status, est_pomos FROM tasks WHERE goal_id IS NOT NULL")
        pomos = {r["task_id"]: r["n"] for r in self.q(
            "SELECT task_id, COUNT(*) AS n FROM sessions WHERE task_id IS NOT NULL AND status!='discarded' GROUP BY task_id")}
        for g in goals:
            ts = [t for t in tasks if t["goal_id"] == g["id"]]
            g["task_total"] = len(ts)
            g["task_done"] = sum(1 for t in ts if t["status"] == "done")
            g["est_pomos"] = sum(t["est_pomos"] or 0 for t in ts)
            g["done_pomos"] = sum(pomos.get(t["id"], 0) for t in ts)
            g["progress"] = round(g["task_done"] / g["task_total"], 3) if g["task_total"] else 0
            g["days_left"] = None
            if g["deadline"]:
                try:
                    dl = _dt.date.fromisoformat(g["deadline"][:10])
                    g["days_left"] = (dl - _today()).days
                except Exception:
                    pass
        return goals

    def add_goal(self, data: dict) -> int:
        title = (data.get("title") or "").strip()[:80]
        if not title:
            raise ValueError("title required")
        gid = self.x("INSERT INTO goals(title, note, deadline, created_at) VALUES(?,?,?,?)",
                     (title, (data.get("note") or "")[:400], data.get("deadline") or None, now_str()))
        return gid

    def update_goal(self, gid: int, patch: dict) -> bool:
        row = self.q1("SELECT * FROM goals WHERE id=?", (gid,))
        if not row:
            return False
        self.x("UPDATE goals SET title=?, note=?, deadline=?, done=? WHERE id=?", (
            (patch.get("title") if patch.get("title") is not None else row["title"])[:80] or row["title"],
            patch.get("note") if patch.get("note") is not None else row["note"],
            patch.get("deadline") if "deadline" in patch else row["deadline"],
            int(bool(patch.get("done"))) if "done" in patch else row["done"],
            gid,
        ))
        return True

    def delete_goal(self, gid: int) -> bool:
        self.x("UPDATE tasks SET goal_id=NULL WHERE goal_id=?", (gid,))
        self.x("DELETE FROM goals WHERE id=?", (gid,))
        return True

    # -- tasks -------------------------------------------------------------
    def list_tasks(self) -> list[dict]:
        rows = self.q(
            """SELECT t.*, COALESCE(s.name, ?) AS subject_name, COALESCE(s.color, ?) AS subject_color,
                      g.title AS goal_title
               FROM tasks t LEFT JOIN subjects s ON s.id=t.subject_id
               LEFT JOIN goals g ON g.id=t.goal_id
               ORDER BY (t.status='done') ASC, (t.completed_at IS NULL) ASC, t.completed_at DESC,
                        (t.due_date IS NULL) ASC, t.due_date ASC, t.id DESC""",
            (DEFAULT_SUBJECT, DEFAULT_SUBJECT_COLOR),
        )
        pomos = {r["task_id"]: r for r in self.q(
            "SELECT task_id, COUNT(*) AS n, SUM(elapsed_sec) AS sec FROM sessions WHERE task_id IS NOT NULL AND status!='discarded' GROUP BY task_id")}
        for r in rows:
            p = pomos.get(r["id"]) or {"n": 0, "sec": 0}
            r["done_pomos"] = p["n"]
            r["seconds"] = p["sec"] or 0
        return rows

    def add_task(self, data: dict) -> int:
        title = (data.get("title") or "").strip()[:120]
        if not title:
            raise ValueError("title required")
        subject_id = data.get("subject_id")
        if subject_id and not self.q1("SELECT id FROM subjects WHERE id=?", (subject_id,)):
            subject_id = self.default_subject_id
        return self.x(
            "INSERT INTO tasks(title, subject_id, goal_id, est_pomos, due_date, note, created_at, status) VALUES(?,?,?,?,?,?,?,?)",
            (title, subject_id, data.get("goal_id"), max(1, min(99, int(data.get("est_pomos") or 1))),
             data.get("due_date") or None, (data.get("note") or "")[:400], now_str(), "open"),
        )

    def update_task(self, tid: int, patch: dict) -> bool:
        row = self.q1("SELECT * FROM tasks WHERE id=?", (tid,))
        if not row:
            return False
        status = patch.get("status", row["status"])
        completed_at = row["completed_at"]
        if status == "done" and row["status"] != "done":
            completed_at = now_str()
        elif status != "done":
            completed_at = None
        subject_id = patch.get("subject_id", row["subject_id"])
        if subject_id and not self.q1("SELECT id FROM subjects WHERE id=?", (subject_id,)):
            subject_id = self.default_subject_id
        self.x(
            "UPDATE tasks SET title=?, subject_id=?, goal_id=?, est_pomos=?, status=?, due_date=?, note=?, completed_at=? WHERE id=?",
            ((patch.get("title") if patch.get("title") is not None else row["title"]).strip()[:120] or row["title"],
             subject_id, patch.get("goal_id", row["goal_id"]),
             int(patch.get("est_pomos", row["est_pomos"]) or 1), status,
             patch.get("due_date", row["due_date"]), patch.get("note", row["note"]), completed_at, tid),
        )
        return True

    def delete_task(self, tid: int) -> bool:
        self.x("UPDATE sessions SET task_id=NULL WHERE task_id=?", (tid,))
        self.x("DELETE FROM tasks WHERE id=?", (tid,))
        return True

    # -- sessions ----------------------------------------------------------
    SESSION_SELECT = """SELECT s.*, COALESCE(su.name, ?) AS subject_name, COALESCE(su.color, ?) AS subject_color,
                               t.title AS task_title
                        FROM sessions s LEFT JOIN subjects su ON su.id=s.subject_id
                        LEFT JOIN tasks t ON t.id=s.task_id"""
    SESSION_ARGS = (DEFAULT_SUBJECT, DEFAULT_SUBJECT_COLOR)

    def list_sessions(self, date: Optional[str] = None, limit: int = 200, offset: int = 0) -> list[dict]:
        sql = self.SESSION_SELECT
        args: list = list(self.SESSION_ARGS)
        if date:
            sql += " WHERE s.date=?"
            args.append(date)
        sql += " ORDER BY s.started_at DESC LIMIT ? OFFSET ?"
        args += [int(limit), int(offset)]
        return self.q(sql, tuple(args))

    def add_session(self, data: dict) -> Optional[int]:
        elapsed = int(data.get("elapsed_sec") or 0)
        if elapsed <= 0:
            return None
        now = time.time()
        started_ts = data.get("started_ts")
        if started_ts is None:
            started_str = data.get("started_at") or now_str(now - elapsed)
            try:
                started_ts = _dt.datetime.strptime(started_str[:19], "%Y-%m-%d %H:%M:%S").timestamp()
            except Exception:
                started_ts = now - elapsed
            started_str = now_str(started_ts)
        else:
            started_str = now_str(started_ts)
        ended_str = data.get("ended_at") or now_str(started_ts + elapsed)
        subject_id = data.get("subject_id") or self.default_subject_id
        if not self.q1("SELECT id FROM subjects WHERE id=?", (subject_id,)):
            subject_id = self.default_subject_id
        task_id = data.get("task_id")
        if task_id and not self.q1("SELECT id FROM tasks WHERE id=?", (task_id,)):
            task_id = None
        sid = self.x(
            "INSERT INTO sessions(date, started_at, ended_at, duration_sec, elapsed_sec, mode, status, subject_id, task_id, note, keywords, created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (date_of(started_ts), started_str, ended_str, int(data.get("duration_sec") or elapsed), elapsed,
             "focus", data.get("status") or "completed", subject_id, task_id,
             (data.get("note") or ""), (data.get("keywords") or ""), now_str()),
        )
        # NOTE: the note is no longer parsed line-by-line into the tree.
        # generate_notes() turns it into full topic notes + outline points.
        return sid

    def update_session(self, sid: int, patch: dict) -> bool:
        row = self.q1("SELECT * FROM sessions WHERE id=?", (sid,))
        if not row:
            return False
        note = patch.get("note", row["note"])
        keywords = patch.get("keywords", row.get("keywords") or "")
        subject_id = patch.get("subject_id", row["subject_id"]) or self.default_subject_id
        if not self.q1("SELECT id FROM subjects WHERE id=?", (subject_id,)):
            subject_id = self.default_subject_id
        task_id = patch.get("task_id", row["task_id"])
        if task_id and not self.q1("SELECT id FROM tasks WHERE id=?", (task_id,)):
            task_id = None
        elapsed = max(0, int(patch.get("elapsed_sec", row["elapsed_sec"]) or row["elapsed_sec"]))
        self.x("UPDATE sessions SET subject_id=?, task_id=?, note=?, keywords=?, elapsed_sec=?, status=? WHERE id=?", (
            subject_id, task_id, note, keywords, elapsed,
            patch.get("status", row["status"]),
            sid,
        ))
        if subject_id != (row["subject_id"] or self.default_subject_id):
            # notes derived from this session follow it to the new subject (clash: keep newer)
            for n in self.q("SELECT * FROM topic_notes WHERE session_id=?", (sid,)):
                clash = self.q1("SELECT * FROM topic_notes WHERE subject_id=? AND norm=? AND id!=?",
                                (subject_id, n["norm"], n["id"]))
                if not clash:
                    self.x("UPDATE topic_notes SET subject_id=? WHERE id=?", (subject_id, n["id"]))
                elif (n["updated_at"] or "") > (clash["updated_at"] or ""):
                    self.x("DELETE FROM topic_notes WHERE id=?", (clash["id"],))
                    self.x("UPDATE topic_notes SET subject_id=? WHERE id=?", (subject_id, n["id"]))
                else:
                    self.x("DELETE FROM topic_notes WHERE id=?", (n["id"],))
        if (note or "").strip() != (row["note"] or "").strip():
            # study content changed -> its AI note is stale, let it be generated again
            self.x("UPDATE sessions SET ai_state='', ai_error='' WHERE id=?", (sid,))
        return True

    def delete_session(self, sid: int) -> bool:
        self.x("DELETE FROM knowledge_links WHERE session_id=?", (sid,))
        # derived notes go with the record; manually edited notes survive (unlink only)
        self.x("DELETE FROM topic_notes WHERE session_id=? AND source IN ('ai','raw')", (sid,))
        self.x("UPDATE topic_notes SET session_id=NULL WHERE session_id=?", (sid,))
        self.x("DELETE FROM focus_reports WHERE session_id=?", (sid,))
        self.x("DELETE FROM sessions WHERE id=?", (sid,))
        self.x("DELETE FROM knowledge_points WHERE source='note' AND id NOT IN (SELECT point_id FROM knowledge_links)")
        return True

    # -- focus reports (M1: foreground-window attention report) ------------
    def save_focus_report(self, session_id: int, report: dict) -> None:
        self.x(
            "INSERT INTO focus_reports(session_id, on_task_pct, score, drift_count, tracked_sec, duration_sec, report_json, created_at) "
            "VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(session_id) DO UPDATE SET "
            "on_task_pct=excluded.on_task_pct, score=excluded.score, drift_count=excluded.drift_count, "
            "tracked_sec=excluded.tracked_sec, duration_sec=excluded.duration_sec, "
            "report_json=excluded.report_json, created_at=excluded.created_at",
            (session_id, report.get("on_task_pct", 0), report.get("score", 0), report.get("drift_count", 0),
             report.get("tracked_sec", 0), report.get("duration_sec", 0),
             json.dumps(report, ensure_ascii=False), now_str()),
        )

    def get_focus_report(self, session_id: int) -> Optional[dict]:
        row = self.q1("SELECT * FROM focus_reports WHERE session_id=?", (session_id,))
        if not row:
            return None
        try:
            data = json.loads(row["report_json"] or "{}")
        except Exception:
            data = {}
        if not isinstance(data, dict):
            data = {}
        data["session_id"] = session_id
        return data

    # -- knowledge ---------------------------------------------------------
    def _subject_of_session(self, s: dict) -> int:
        return s["subject_id"] or self.default_subject_id

    def upsert_knowledge_from_session(self, sid: int) -> int:
        s = self.q1(self.SESSION_SELECT + " WHERE s.id=?", self.SESSION_ARGS + (sid,))
        if not s or not (s["note"] or "").strip():
            return 0
        subject_id = self._subject_of_session(s)
        default_topic = (s.get("task_title") or "要点").strip()[:28] or "要点"
        pts = parse_note(s["note"], default_topic)
        created = s["started_at"] or now_str()
        date = s["date"] or date_of(time.time())
        n = 0
        for topic, text in pts:
            norm = normalize(text)
            if not norm:
                continue
            row = self.q1("SELECT * FROM knowledge_points WHERE subject_id=? AND norm=?", (subject_id, norm))
            if row:
                pid = row["id"]
                if row["source"] == "note":
                    self.x("UPDATE knowledge_points SET hits=hits+1, topic=? WHERE id=?", (topic, pid))
            else:
                pid = self.x(
                    "INSERT INTO knowledge_points(subject_id, topic, text, norm, source, created_at, date, hits) VALUES(?,?,?,?,?,?,?,1)",
                    (subject_id, topic, text, norm, "note", created, date),
                )
            self.x("INSERT OR IGNORE INTO knowledge_links(session_id, point_id) VALUES(?,?)", (sid, pid))
            n += 1
        return n

    def rebuild_knowledge(self) -> dict:
        """知识树现在只有「笔记」这一层：这个动作 = 清掉旧版遗留的要点/关联数据。"""
        with self.lock:
            n1 = self.q1("SELECT COUNT(*) AS n FROM knowledge_points")["n"]
            n2 = self.q1("SELECT COUNT(*) AS n FROM knowledge_links")["n"]
            self.x("DELETE FROM knowledge_links")
            self.x("DELETE FROM knowledge_points")
        return {"sessions": 0, "points": 0, "removed": n1 + n2}

    def add_knowledge_point(self, data: dict) -> int:
        subject_id = data.get("subject_id") or self.default_subject_id
        topic = (data.get("topic") or "要点").strip()[:28] or "要点"
        text = (data.get("text") or "").strip()[:120]
        if not text:
            raise ValueError("text required")
        norm = normalize(text)
        row = self.q1("SELECT * FROM knowledge_points WHERE subject_id=? AND norm=?", (subject_id, norm))
        if row:
            self.x("UPDATE knowledge_points SET hits=hits+1 WHERE id=?", (row["id"],))
            return row["id"]
        return self.x(
            "INSERT INTO knowledge_points(subject_id, topic, text, norm, source, created_at, date, hits) VALUES(?,?,?,?,?,?,?,1)",
            (subject_id, topic, text, norm, data.get("source") or "manual", now_str(), _today().isoformat()),
        )

    def review_point(self, pid: int, mastered: Optional[int] = None) -> bool:
        row = self.q1("SELECT * FROM knowledge_points WHERE id=?", (pid,))
        if not row:
            return False
        mastered_val = row["mastered"] if mastered is None else int(bool(mastered))
        self.x("UPDATE knowledge_points SET mastered=?, reviews=reviews+1, last_review_at=? WHERE id=?",
               (mastered_val, now_str(), pid))
        return True

    def delete_point(self, pid: int) -> bool:
        self.x("DELETE FROM knowledge_links WHERE point_id=?", (pid,))
        self.x("DELETE FROM knowledge_points WHERE id=?", (pid,))
        return True

    # -- full topic notes (generated from 学习内容, shown when you click a topic) ------
    def get_topic_note(self, subject_id: int, topic: str) -> Optional[dict]:
        return self.q1("SELECT * FROM topic_notes WHERE subject_id=? AND norm=?", (subject_id, normalize(topic)))

    def get_topic_note_by_id(self, nid: int) -> Optional[dict]:
        return self.q1("SELECT * FROM topic_notes WHERE id=?", (nid,))

    def upsert_topic_note(self, subject_id: int, topic: str, content: str, source: str = "ai",
                          session_id: Optional[int] = None) -> Optional[int]:
        topic = (topic or "").strip()[:48]
        norm = normalize(topic)
        if not topic or not norm:
            return None
        now = now_str()
        row = self.get_topic_note(subject_id, topic)
        if row:
            self.x("UPDATE topic_notes SET topic=?, content=?, source=?, session_id=COALESCE(?, session_id), updated_at=? WHERE id=?",
                   (topic, content, source, session_id, now, row["id"]))
            return row["id"]
        return self.x(
            "INSERT INTO topic_notes(subject_id, topic, norm, content, source, session_id, created_at, updated_at) VALUES(?,?,?,?,?,?,?,?)",
            (subject_id, topic, norm, content, source, session_id, now, now))

    def delete_topic_note(self, nid: int) -> bool:
        self.x("DELETE FROM topic_notes WHERE id=?", (nid,))
        return True

    def knowledge_tree(self) -> dict:
        """Tree = 知识树 -> 学科 -> 主题（一篇笔记一个主题节点），点主题就是看笔记。

        Legacy outline points (knowledge_points) are no longer part of the tree.
        """
        subjects = {s["id"]: s for s in self.list_subjects()}
        notes = self.q("SELECT id, subject_id, topic, source, updated_at, created_at FROM topic_notes ORDER BY subject_id, id")
        by_subject: dict[int, list[dict]] = defaultdict(list)
        for n in notes:
            by_subject[n["subject_id"]].append(n)

        def subj_order(sid: int):
            s = subjects.get(sid)
            if not s:
                return (3, sid)
            if s["name"] == DEFAULT_SUBJECT:
                return (2, sid)
            return (0, sid)

        tree_children = []
        flat = []
        for sid in sorted(by_subject.keys(), key=subj_order):
            s = subjects.get(sid) or {"name": DEFAULT_SUBJECT, "color": DEFAULT_SUBJECT_COLOR}
            topics = []
            for i, n in enumerate(by_subject[sid]):
                upd = n["updated_at"] or n["created_at"] or ""
                node = {"id": f"s{sid}-t{i}", "name": n["topic"], "kind": "topic", "children": [],
                        "subject_id": sid, "subject_name": s["name"], "subject_color": s["color"],
                        "has_note": True, "note_id": n["id"], "note_updated": upd,
                        "note_date": upd[:10], "date": upd[:10], "topic": n["topic"],
                        "source": n["source"]}
                topics.append(node)
                flat.append({**node, "pid": n["id"]})
            tree_children.append({
                "id": f"s{sid}", "sid": sid, "name": s["name"], "color": s["color"], "kind": "subject",
                "children": topics, "count": len(topics),
            })
        return {"name": "知识树", "kind": "root", "children": tree_children,
                "points": flat, "total": len(flat)}

    def pending_summary(self) -> Optional[dict]:
        """Most recent finished focus session whose 学习内容 exists but whose AI note isn't done yet.

        ai_state '' = not started, 'running', 'error' (card stays so the user can retry);
        'done' / 'skipped' hide the card.
        """
        since = (_today() - _dt.timedelta(days=1)).isoformat()
        row = self.q1(
            self.SESSION_SELECT + " WHERE s.status IN ('completed','partial') AND trim(COALESCE(s.note,'')) != '' "
            "AND COALESCE(s.ai_state,'') IN ('','running','error') "
            "AND s.elapsed_sec >= 120 AND s.date >= ? ORDER BY s.started_at DESC LIMIT 1",
            self.SESSION_ARGS + (since,),
        )
        if row:
            fr = self.q1("SELECT score, on_task_pct, drift_count FROM focus_reports WHERE session_id=?", (row["id"],))
            if fr:
                row["focus_score"] = fr["score"]
                row["focus_on_task_pct"] = fr["on_task_pct"]
                row["focus_drift_count"] = fr["drift_count"]
        return row

    # -- stats -------------------------------------------------------------
    def stats(self) -> dict:
        today = _today()
        ts = today.isoformat()
        monday = today - _dt.timedelta(days=today.weekday())
        week_dates = [(monday + _dt.timedelta(days=i)).isoformat() for i in range(7)]
        prev_monday = monday - _dt.timedelta(days=7)
        prev_dates = {(prev_monday + _dt.timedelta(days=i)).isoformat() for i in range(7)}

        rows = self.q("SELECT date, elapsed_sec, status, subject_id, started_at FROM sessions WHERE status!='discarded'")
        day_sec: dict[str, int] = defaultdict(int)
        day_pomos: dict[str, int] = defaultdict(int)
        subj_sec: dict[int, int] = defaultdict(int)
        subj_week: dict[int, int] = defaultdict(int)
        subj_today: dict[int, int] = defaultdict(int)
        week_sec = prev_week_sec = 0
        total_sec = total_pomos = 0
        for r in rows:
            d = r["date"]
            sec = int(r["elapsed_sec"] or 0)
            day_sec[d] += sec
            if r["status"] == "completed":
                day_pomos[d] += 1
            subj_sec[r["subject_id"] or self.default_subject_id] += sec
            if d == ts:
                subj_today[r["subject_id"] or self.default_subject_id] += sec
            if d in week_dates:
                week_sec += sec
                subj_week[r["subject_id"] or self.default_subject_id] += sec
            if d in prev_dates:
                prev_week_sec += sec
            total_sec += sec
            total_pomos += 1 if r["status"] == "completed" else 0

        # streak
        active = sorted(d for d, s in day_sec.items() if s >= 60)
        active_set = set(active)
        streak = 0
        cur = today if ts in active_set else today - _dt.timedelta(days=1)
        while cur.isoformat() in active_set:
            streak += 1
            cur -= _dt.timedelta(days=1)
        best = 0
        run = 0
        prev_d = None
        for d in active:
            dd = _dt.date.fromisoformat(d)
            if prev_d and (dd - prev_d).days == 1:
                run += 1
            else:
                run = 1
            best = max(best, run)
            prev_d = dd

        heat_days = 26 * 7
        start = today - _dt.timedelta(days=heat_days - 1)
        # align heatmap so it ends on today; pad leading days back to Monday
        heat = []
        for i in range(heat_days):
            d = start + _dt.timedelta(days=i)
            heat.append({"date": d.isoformat(), "weekday": d.weekday(), "sec": day_sec.get(d.isoformat(), 0)})

        subjects = []
        names = {s["id"]: s for s in self.list_subjects()}
        for sid, sec in subj_sec.items():
            s = names.get(sid)
            if not s:
                continue
            subjects.append({
                "id": sid, "name": s["name"], "color": s["color"], "sec": sec,
                "today_sec": subj_today.get(sid, 0),
                "week_sec": subj_week.get(sid, 0),
                "share": round(sec / total_sec, 4) if total_sec else 0,
            })
        subjects.sort(key=lambda x: -x["sec"])

        # 知识 = 主题笔记数（topic_notes），"本周新增" 按最后更新日期落在本周算
        kp = self.q1("SELECT COUNT(*) AS n FROM topic_notes") or {"n": 0}
        week_start_iso = monday.isoformat()
        kp_week = self.q1("SELECT COUNT(*) AS n FROM topic_notes WHERE substr(COALESCE(updated_at,''),1,10) >= ?", (week_start_iso,))["n"]
        first = self.q1("SELECT MIN(date) AS d FROM sessions WHERE status!='discarded'")

        tasks_open = self.q1("SELECT COUNT(*) AS n FROM tasks WHERE status='open'")["n"]
        tasks_done = self.q1("SELECT COUNT(*) AS n FROM tasks WHERE status='done'")["n"]

        return {
            "today": ts,
            "today_sec": day_sec.get(ts, 0),
            "today_pomos": day_pomos.get(ts, 0),
            "week_sec": week_sec,
            "prev_week_sec": prev_week_sec,
            "week_pomos": sum(day_pomos.get(d, 0) for d in week_dates),
            "total_sec": total_sec,
            "total_pomos": total_pomos,
            "total_sessions": len(rows),
            "active_days": len(active),
            "streak": streak,
            "best_streak": best,
            "week_start": week_dates[0],
            "week": [{"date": d, "weekday": _dt.date.fromisoformat(d).weekday(), "sec": day_sec.get(d, 0), "pomos": day_pomos.get(d, 0)} for d in week_dates],
            "heatmap": heat,
            "subjects": subjects,
            "knowledge": {"total": kp["n"] or 0, "week_new": kp_week, "unit": "篇"},
            "tasks": {"open": tasks_open, "done": tasks_done},
            "first_day": first["d"] if first and first["d"] else None,
        }

    def export_all(self) -> dict:
        return {
            "exported_at": now_str(),
            "settings": self.get_settings(),
            "subjects": self.list_subjects(),
            "goals": self.q("SELECT * FROM goals"),
            "tasks": self.q("SELECT * FROM tasks"),
            "sessions": self.q("SELECT * FROM sessions"),
            "knowledge_points": self.q("SELECT * FROM knowledge_points"),
            "knowledge_links": self.q("SELECT * FROM knowledge_links"),
        }


# ---------------------------------------------------------------------------
# Timer engine
# ---------------------------------------------------------------------------

SOUND_STYLES = ("harp", "wood", "wind")          # 竖琴 / 木琴 / 风铃


def sound_file(kind: str, style: str = "harp") -> str:
    """提示音文件名（web/assets 下）：chime_<style>.wav / chime_<style>_break.wav。"""
    st = style if style in SOUND_STYLES else "harp"
    return f"chime_{st}_break.wav" if kind == "break" else f"chime_{st}.wav"


def _play_sound(kind: str, style: str = "harp") -> None:
    try:
        import winsound  # type: ignore
        path = os.path.join(APP_DIR, "web", "assets", sound_file(kind, style))
        if not os.path.exists(path):
            path = os.path.join(APP_DIR, "web", "assets", "chime.wav")
        if os.path.exists(path):
            winsound.PlaySound(path, winsound.SND_FILENAME | winsound.SND_ASYNC)
    except Exception:
        pass


class TimerEngine:
    """Single source of truth for the pomodoro state machine.

    mode   : focus | short | long
    status : idle | running | paused
    """

    def __init__(self, db: DB, sound: bool = True, sampler=None):
        self.db = db
        self.lock = threading.RLock()
        self.sound_enabled = sound
        self.settings = db.get_settings()
        self.mode = "focus"
        self.status = "idle"
        self.duration = self._dur("focus")
        self.remaining = float(self.duration)
        self.end_at: Optional[float] = None
        self.phase_started: Optional[float] = None
        self.cycle = 0
        self.ctx: dict[str, Any] = {"subject_id": self.db.default_subject_id, "task_id": None, "note": ""}
        self.events: list[dict] = []
        self._ev_id = 0
        self.focus = pt_focus.FocusMonitor(sampler)
        self._restore()
        threading.Thread(target=self._loop, daemon=True, name="pomotree-timer").start()

    # -- helpers -----------------------------------------------------------
    def _focus_ctx(self) -> dict:
        ctx = dict(self.ctx)
        sub = self.db.q1("SELECT name FROM subjects WHERE id=?", (ctx.get("subject_id"),))
        ctx["subject_name"] = sub["name"] if sub else ""
        t = self.db.q1("SELECT title FROM tasks WHERE id=?", (ctx.get("task_id"),)) if ctx.get("task_id") else None
        ctx["task_title"] = t["title"] if t else ""
        return ctx

    def _dur(self, mode: str) -> int:
        s = self.settings
        if mode == "short":
            return max(1, int(s["short_min"])) * 60
        if mode == "long":
            return max(1, int(s["long_min"])) * 60
        return max(1, int(s["focus_min"])) * 60

    def _emit(self, type_: str, **meta) -> None:
        self._ev_id += 1
        ev = {"id": self._ev_id, "type": type_, "ts": time.time(), **meta}
        self.events.append(ev)
        self.events = self.events[-40:]

    def _persist(self) -> None:
        self.db.kv_set("timer", {
            "mode": self.mode, "status": self.status, "duration": self.duration,
            "remaining": self.remaining, "end_at": self.end_at, "phase_started": self.phase_started,
            "cycle": self.cycle, "ctx": self.ctx, "ev_id": self._ev_id,
        })

    def _restore(self) -> None:
        st = self.db.kv_get("timer")
        if not isinstance(st, dict):
            return
        try:
            self.mode = st.get("mode", "focus")
            self.cycle = int(st.get("cycle", 0))
            self.ctx = {**self.ctx, **(st.get("ctx") or {})}
            self._ev_id = int(st.get("ev_id", 0))
            self.duration = int(st.get("duration", self._dur(self.mode)))
            self.phase_started = st.get("phase_started")
            status = st.get("status", "idle")
            self.end_at = st.get("end_at")
            self.remaining = float(st.get("remaining", self.duration))
            if status == "running" and self.end_at:
                if self.end_at <= time.time():
                    # finished while app was closed -> record it, then settle on next phase
                    self._finish_phase(ended_at=self.end_at)
                else:
                    self.status = "running"
                    if self.mode == "focus":
                        self.focus.start_phase(self.phase_started, self.ctx)
            elif status == "paused":
                self.status = "paused"
            else:
                self.status = "idle"
                self.remaining = float(self.duration)
        except Exception:
            traceback.print_exc()
            self.mode, self.status = "focus", "idle"
            self.duration = self._dur("focus")
            self.remaining = float(self.duration)
            self.end_at = None
            self.phase_started = None

    # -- queries -----------------------------------------------------------
    def elapsed(self) -> float:
        with self.lock:
            if self.status == "running" and self.end_at:
                return max(0.0, min(self.duration, self.duration - (self.end_at - time.time())))
            if self.status == "paused":
                return max(0.0, self.duration - self.remaining)
            return 0.0

    def state(self) -> dict:
        with self.lock:
            now = time.time()
            if self.status == "running" and self.end_at:
                remaining = max(0.0, self.end_at - now)
            else:
                remaining = float(self.remaining)
            return {
                "mode": self.mode,
                "status": self.status,
                "duration": int(self.duration),
                "remaining": round(remaining, 2),
                "elapsed": round(self.elapsed(), 1),
                "end_at": self.end_at,
                "cycle": self.cycle,
                "long_every": int(self.settings["long_every"]),
                "ctx": dict(self.ctx),
                "ev_id": self._ev_id,
                "server_time": now,
                "monitoring": bool(self.settings.get("focus_monitor")) and self.focus.sampler is not None and self.mode == "focus" and self.status == "running",
            }

    def events_since(self, ev_id: int) -> list[dict]:
        with self.lock:
            return [e for e in self.events if e["id"] > ev_id]

    # -- transitions -------------------------------------------------------
    def _begin_running(self, now: Optional[float] = None) -> None:
        now = now or time.time()
        self.status = "running"
        self.end_at = now + max(1.0, self.remaining)
        self.phase_started = now

    def _finish_phase(self, ended_at: Optional[float] = None) -> None:
        """Called when a phase completes on its own (timer hit zero)."""
        now = ended_at or time.time()
        old_mode = self.mode
        finished_duration = self.duration
        session_id = None
        if old_mode == "focus":
            started = self.phase_started or (now - self.duration)
            # record the finished pomodoro (also when it ended while the app was closed)
            session_id = self.db.add_session({
                "started_ts": started, "ended_at": now_str(now), "duration_sec": self.duration,
                "elapsed_sec": self.duration, "status": "completed",
                "subject_id": self.ctx.get("subject_id"), "task_id": self.ctx.get("task_id"),
                "note": self.ctx.get("note") or "",
            })
            if self.focus.sample_count:
                rep = self.focus.finalize(finished_duration, self._focus_ctx(), started, now,
                                          int(self.settings.get("focus_poll_sec", 5)))
                if rep is not None:
                    self.db.save_focus_report(session_id, rep)
            else:
                self.focus.discard()
            # the note belonged to *this* pomodoro; start the next one with a clean sheet
            # (subject / task stay, so consecutive pomodoros keep their context)
            self.ctx["note"] = ""
            self.cycle += 1
            le = max(1, int(self.settings["long_every"]))
            nxt = "long" if self.cycle % le == 0 else "short"
        else:
            nxt = "focus"
            if old_mode == "long":
                self.cycle = 0
        self.mode = nxt
        self.duration = self._dur(nxt)
        self.remaining = float(self.duration)
        self.status = "idle"
        self.end_at = None
        self.phase_started = None
        auto = self.settings["auto_start_break"] if nxt != "focus" else self.settings["auto_start_focus"]
        if auto:
            self._begin_running(now)
            if self.mode == "focus":
                self.focus.start_phase(self.phase_started, self.ctx)
        self._emit("phase_done", finished=old_mode, next=nxt, auto_started=bool(auto),
                   session_id=session_id, duration=finished_duration)
        if self.sound_enabled and self.settings.get("sound", True):
            threading.Thread(
                target=_play_sound,
                args=("focus" if old_mode == "focus" else "break",
                      self.settings.get("sound_style", "harp")),
                daemon=True).start()
        if old_mode == "focus" and session_id:
            autogen_session_notes(self.db, session_id)      # 学习内容 -> AI 详细笔记（后台）
        self._persist()

    def _loop(self) -> None:
        while True:
            time.sleep(0.2)
            try:
                with self.lock:
                    now = time.time()
                    if self.status == "running" and self.end_at and now >= self.end_at:
                        self._finish_phase(now)
                    if (self.status == "running" and self.mode == "focus"
                            and self.settings.get("focus_monitor")):
                        self.focus.tick(now, self.settings.get("focus_poll_sec", 5), self.ctx)
            except Exception:
                traceback.print_exc()

    # -- commands ----------------------------------------------------------
    def start(self) -> dict:
        with self.lock:
            was_paused = self.status == "paused"
            if self.status == "idle":
                self.remaining = float(self.duration)
                self._begin_running()
                self._emit("started", mode=self.mode)
            elif self.status == "paused":
                self._begin_running()
                self._emit("resumed", mode=self.mode)
            if self.mode == "focus" and self.status == "running":
                # 续跑（暂停后恢复）保留已采样本；全新开始才清空重采。
                # _begin_running 会把 phase_started 重置为 now，不能用它区分新阶段/续跑。
                if was_paused:
                    self.focus.resume(self.phase_started, self.ctx)
                else:
                    self.focus.start_phase(self.phase_started, self.ctx)
            self._persist()
            return self.state()

    def pause(self) -> dict:
        with self.lock:
            if self.status == "running" and self.end_at:
                self.remaining = max(0.0, self.end_at - time.time())
                self.end_at = None
                self.status = "paused"
                self.focus.pause()
                self._emit("paused", mode=self.mode)
            self._persist()
            return self.state()

    def toggle(self) -> dict:
        with self.lock:
            if self.status == "running":
                return self.pause()
            return self.start()

    def _record_partial(self, min_sec: int = 60) -> Optional[int]:
        el = int(self.elapsed())
        if self.mode == "focus" and el >= min_sec:
            started = self.phase_started or (time.time() - el)
            sid = self.db.add_session({
                "started_ts": started, "ended_at": now_str(), "duration_sec": self.duration,
                "elapsed_sec": el, "status": "partial",
                "subject_id": self.ctx.get("subject_id"), "task_id": self.ctx.get("task_id"),
                "note": self.ctx.get("note") or "",
            })
            self.ctx["note"] = ""
            if self.focus.sample_count:
                rep = self.focus.finalize(el, self._focus_ctx(), started, time.time(),
                                          int(self.settings.get("focus_poll_sec", 5)))
                if rep is not None:
                    self.db.save_focus_report(sid, rep)
            else:
                self.focus.discard()
            autogen_session_notes(self.db, sid)
            return sid
        if self.mode == "focus":
            self.ctx["note"] = ""
            self.focus.discard()
        return None

    def abandon(self) -> dict:
        """Give up the current phase. Partial focus (>1min) is kept in the log."""
        with self.lock:
            sid = self._record_partial()
            self.mode = "focus"
            self.duration = self._dur("focus")
            self.remaining = float(self.duration)
            self.status = "idle"
            self.end_at = None
            self.phase_started = None
            self._emit("abandoned", session_id=sid)
            self._persist()
            return self.state()

    def skip(self) -> dict:
        """Jump to the next phase without counting a completed pomodoro."""
        with self.lock:
            old_mode = self.mode
            sid = self._record_partial()
            if old_mode == "focus":
                nxt = "short"
            else:
                nxt = "focus"
                if old_mode == "long":
                    self.cycle = 0
            self.mode = nxt
            self.duration = self._dur(nxt)
            self.remaining = float(self.duration)
            self.status = "idle"
            self.end_at = None
            self.phase_started = None
            self._emit("skipped", finished=old_mode, next=nxt, session_id=sid)
            self._persist()
            return self.state()

    def reset(self) -> dict:
        with self.lock:
            if self.mode == "focus" and self.status != "idle":
                self._record_partial()
            self.mode = "focus"
            self.duration = self._dur("focus")
            self.remaining = float(self.duration)
            self.status = "idle"
            self.end_at = None
            self.phase_started = None
            self._emit("reset")
            self._persist()
            return self.state()

    def set_context(self, patch: dict) -> dict:
        with self.lock:
            subj = patch.get("subject_id", self.ctx.get("subject_id"))
            if subj is not None:
                try:
                    row = self.db.q1("SELECT id FROM subjects WHERE id=?", (int(subj),))
                except (TypeError, ValueError):
                    row = None
                self.ctx["subject_id"] = row["id"] if row else self.db.default_subject_id
            if "task_id" in patch:
                tid = patch.get("task_id")
                try:
                    tid = int(tid) if tid else None
                except (TypeError, ValueError):
                    tid = None
                t = self.db.q1("SELECT id, subject_id FROM tasks WHERE id=?", (tid,)) if tid else None
                self.ctx["task_id"] = t["id"] if t else None
                if t and t["subject_id"] and self.db.q1("SELECT id FROM subjects WHERE id=?", (t["subject_id"],)):
                    self.ctx["subject_id"] = t["subject_id"]
            if "note" in patch:
                self.ctx["note"] = (patch.get("note") or "")[:4000]
            self._persist()
            return self.state()

    def apply_settings(self) -> None:
        with self.lock:
            self.settings = self.db.get_settings()
            if self.status == "idle":
                self.duration = self._dur(self.mode)
                self.remaining = float(self.duration)
            self._persist()


# ---------------------------------------------------------------------------
# Optional AI organisation of notes into a mind-map structure
# ---------------------------------------------------------------------------

def _find_api_key(env_name: str) -> Optional[str]:
    key = os.environ.get(env_name)
    if key:
        return key.strip()
    candidates = [
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "hermes", ".env"),
        os.path.join(os.path.expanduser("~"), ".hermes", ".env"),
    ]
    for p in candidates:
        try:
            if not os.path.exists(p):
                continue
            with open(p, "r", encoding="utf-8", errors="ignore") as f:
                for line in f:
                    line = line.strip()
                    if line.startswith(env_name + "="):
                        v = line.split("=", 1)[1].strip().strip('"').strip("'")
                        if v:
                            return v
        except Exception:
            continue
    return None


def ai_organize(db: DB, session_ids: list[int], settings: Optional[dict] = None) -> dict:
    """Ask an OpenAI-compatible LLM to organise notes into topics -> points."""
    settings = settings or db.get_settings()
    if not session_ids:
        return {"ok": False, "error": "没有可整理的笔记"}
    rows = []
    for sid in session_ids:
        s = db.q1(db.SESSION_SELECT + " WHERE s.id=?", db.SESSION_ARGS + (sid,))
        if s and (s["note"] or "").strip():
            rows.append(s)
    if not rows:
        return {"ok": False, "error": "这些记录还没有笔记"}
    key = _find_api_key(settings.get("ai_key_env") or "DEEPSEEK_API_KEY")
    if not key:
        return {"ok": False, "error": "未找到 API Key（环境变量或 Hermes .env）"}
    notes = "\n\n".join(f"【{r['subject_name']}｜{r['task_title'] or '学习'}｜{r['started_at'][:16]}】\n{r['note']}" for r in rows)
    prompt = (
        "你是学习笔记整理助手。下面是学生番茄钟里随手记的学习内容。请把它整理成知识树结构：按主题聚类，"
        "每个主题下给出简洁、独立成句的知识点（每条不超过 24 个汉字，保留关键术语/公式/命令，去掉口水话，不要编造没出现的内容）。"
        "如果笔记里有多个学科，请在 subject 字段里给出对应学科名（沿用笔记里的学科）。\n"
        '只输出 JSON，格式：{"groups":[{"subject":"计网","topic":"TCP 拥塞控制","points":["慢启动每 RTT 翻倍","rwnd 是接收方窗口"]}]}\n\n'
        f"笔记：\n{notes}"
    )
    base = (settings.get("ai_base") or "https://api.deepseek.com").rstrip("/")
    url = base + "/chat/completions"
    payload = {
        "model": settings.get("ai_model") or "deepseek-chat",
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.2,
        "response_format": {"type": "json_object"},
    }
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), method="POST", headers={
        "Content-Type": "application/json", "Authorization": f"Bearer {key}"})
    try:
        with urllib.request.urlopen(req, timeout=90) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        content = data["choices"][0]["message"]["content"]
        content = re.sub(r"^```(?:json)?|```$", "", content.strip(), flags=re.M).strip()
        parsed = json.loads(content)
    except urllib.error.HTTPError as e:
        return {"ok": False, "error": f"AI 接口返回 {e.code}: {e.read()[:200].decode('utf-8', 'ignore')}"}
    except Exception as e:
        return {"ok": False, "error": f"AI 整理失败: {e}"}

    added = 0
    subjects = {s["name"]: s for s in db.list_subjects()}
    default_sid = rows[0]["subject_id"] or db.default_subject_id
    for grp in (parsed.get("groups") or []):
        sname = (grp.get("subject") or "").strip()[:24]
        subj_id = default_sid
        if sname:
            if sname in subjects:
                subj_id = subjects[sname]["id"]
            elif sname not in ("综合", "学习", "其他"):
                subj = db.add_subject(sname)
                subjects[subj["name"]] = subj
                subj_id = subj["id"]
        topic = (grp.get("topic") or "要点").strip()[:28]
        for pt in (grp.get("points") or [])[:40]:
            txt = str(pt).strip()[:120]
            if len(txt) < 2:
                continue
            norm = normalize(txt)
            row = db.q1("SELECT * FROM knowledge_points WHERE subject_id=? AND norm=?", (subj_id, norm))
            if row:
                pid = row["id"]
            else:
                pid = db.x(
                    "INSERT INTO knowledge_points(subject_id, topic, text, norm, source, created_at, date, hits) VALUES(?,?,?,?,?,?,?,1)",
                    (subj_id, topic, txt, norm, "ai", now_str(), _today().isoformat()),
                )
                added += 1
            for r in rows:
                db.x("INSERT OR IGNORE INTO knowledge_links(session_id, point_id) VALUES(?,?)", (r["id"], pid))
    return {"ok": True, "added": added, "groups": len(parsed.get("groups") or [])}


# ---------------------------------------------------------------------------
# Keywords -> AI-expanded notes
# ---------------------------------------------------------------------------

KW_SPLIT_RE = re.compile(r"[、，,;；/|]+|\s+")

NOTES_TOPICS_PROMPT = """你是学习笔记助手。下面是一名大学生在番茄钟里写的「学习内容」（学科：{subject}）。学生常常把这次想弄清的主题、问题、要求一条一行写下来。

请把这段内容拆成「主题清单」——每个主题会是知识树上的一个节点（例如 RUP、瀑布模型、敏捷开发、需求工程）。
规则：
- 一条一行写的术语/主题/问题，通常各自成为一个主题。相关的几行合并到同一个主题下：比如“RUP 是什么，与 UML 的关系，特点”“RUP的四个阶段：初始，细化，构造，交付”“给我一个 RUP 开发过程的例子”都属于 RUP，放进 RUP 的 asks 里。
- 主题名用术语本身、不超过 14 个字（RUP、瀑布模型、极限编程（XP）、需求工程…），不要拿整句话当主题名。
- asks 里保留学生原话（可稍微整理），每条一行。学生没细说的主题，asks 给一条主题名本身即可。
- 与学习无关的话（“今天状态不错”“以上是第四章的笔记”）丢掉。
- 最多 {max_topics} 个主题，按出现顺序。

只输出 JSON（不要其它文字）：
{"topics":[{"topic":"RUP","asks":["RUP 是什么，与UML的关系，特点","RUP的四个阶段：初始，细化，构造，交付","给我一个RUP开发过程的例子"]}]}

学生写的内容：
<<<
{note}
>>>
"""

NOTES_TOPIC_PROMPT = """你是学习笔记助手。学生这次的「学习内容」见下（学科：{subject}）。现在只需要为其中一个主题写一篇完整、可独立复习的详细笔记：

主题：{topic}
学生在这个主题下写下的原话 / 要求：
{asks}

学生这次写的全部内容（只作上下文参考，别的主题不用写）：
<<<
{note}
>>>

要求：
1. 写一份 Markdown 笔记（这个主题 600-1200 字，内容多可以到 1500 字），小标题用 `## `：
   ## 定义 —— 是什么，一句话说清，再补一两句准确的展开
   ## 核心内容 —— 把学生 asks 里的每一项都讲到：是什么、为什么、怎么做（阶段 / 步骤 / 角色 / 特点 / 优缺点 / 适用场景 / 例子…），用要点或短段落把机制讲清楚
   ## 易混与易错 —— 和相近概念的区别、常见误解或考点（没有可省略）
   ## 📖 书中原文 —— 仅当学生的内容里有原文摘录时才有（引号、“”、「」、> 引用，或注明 原文/摘抄/照抄/书上说/教材）：必须一字不改地照抄（保留原措辞和标点，不改写、不缩写、不总结），每段用 > 引用块
   ## ❓ 我的问题 —— 学生的问题 / 要求（带 ？，或以“给我一个例子”“为什么”“怎么理解”“区别是什么”“…是什么”开头）逐条回答：每条用 `### 问题：<学生原话>` 开头，下面用几段或几条把答案讲清楚（给理由和依据，不要只丢结论）。学生没有提问/要求就省略这一节
2. 学生有些条目后面标注了“（原书内容）”“（书上原文）”——意思是想要教材里的表述：按主流教材的通行说法整理，放到 ## 📖 书中原文 小节，用 > 引用块，并在该小节开头加一行“> （按主流教材通行表述整理，具体措辞以你的教材为准）”。
3. 依据中国大陆高校通用教材和课程共识（软件工程常用张海藩《软件工程导论》，计算机网络常用谢希仁《计算机网络》）；不要编造页码、论文、精确数字；拿不准时用“多数教材认为……”这类说法。
4. 不要写“本关键词指……”这类空话，也不要只是重复学生原话。

只输出一个 JSON 对象（不要其它文字）：
{"topic":"{topic}","points":["一句话提纲要点（≤26字）","…3-5 条…"],"note":"## 定义\\n…\\n## 核心内容\\n…"}
"""

MAX_TOPICS = 8


def split_keywords(text: str) -> list[str]:
    """Split a keyword line like '结构化方法、RUP' into clean keyword strings."""
    if not text:
        return []
    out, seen = [], set()
    for raw in KW_SPLIT_RE.split(str(text).replace("\n", "、")):
        k = raw.strip().strip("。.,，;；:：")
        k = re.sub(r"^[#\-*·•\d.、)）\s]+", "", k).strip()
        if len(k) < 2 or len(k) > 30:
            continue
        n = normalize(k)
        if n in seen or n in FILLER:
            continue
        seen.add(n)
        out.append(k)
    return out[:8]


def _llm_json(settings: dict, prompt: str, timeout: int = 90, max_tokens: int = 2048) -> tuple[Optional[dict], Optional[str]]:
    """Call an OpenAI-compatible chat endpoint and parse a JSON object reply."""
    key = _find_api_key(settings.get("ai_key_env") or "DEEPSEEK_API_KEY")
    if not key:
        return None, "未找到 API Key（环境变量或 Hermes .env）"
    base = (settings.get("ai_base") or "https://api.deepseek.com").rstrip("/")
    payload = {
        "model": settings.get("ai_model") or "deepseek-chat",
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.3,
        "max_tokens": max_tokens,
        "response_format": {"type": "json_object"},
    }
    # 阿里 DashScope / Token Plan 的 qwen3、deepseek-v4 系列默认开思考：reasoning_content 会把
    # max_tokens 吃光 → finish_reason=length 且 content 为空（"Expecting value: line 1 column 1"）。
    # 只对这类端点显式发 enable_thinking，官方 DeepSeek 不认识这个字段就不发。
    if any(h in base for h in ("token-plan", "dashscope", "maas.aliyuncs.com")):
        payload["enable_thinking"] = bool(settings.get("ai_thinking", False))
    req = urllib.request.Request(base + "/chat/completions", data=json.dumps(payload).encode("utf-8"),
                                 method="POST", headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        choice = data["choices"][0]
        content = choice["message"].get("content") or ""
        if not content.strip():
            if choice.get("finish_reason") == "length":
                return None, ("模型把 max_tokens 全用完了、没有输出正文（finish_reason=length）；"
                              "多为思考模式所致，请关闭思考模式或调高 max_tokens")
            return None, f"模型返回空内容（finish_reason={choice.get('finish_reason')}）"
        content = re.sub(r"^```(?:json)?|```$", "", content.strip(), flags=re.M).strip()
        # strict=False: models sometimes emit literal newlines/tabs inside JSON strings
        try:
            return json.loads(content, strict=False), None
        except json.JSONDecodeError:
            # last resort: escape raw control chars inside the text and retry
            return json.loads(content.replace("\r", "").replace("\t", "\\t"), strict=False), None
    except urllib.error.HTTPError as e:
        return None, f"AI 接口返回 {e.code}: {e.read()[:160].decode('utf-8', 'ignore')}"
    except Exception as e:
        return None, f"AI 调用失败: {e}"


_GEN_RUNNING: set[int] = set()
_GEN_GUARD = threading.Lock()


def _extract_topics(settings: dict, subject: str, note_text: str, errs: list) -> list[tuple[str, list[str]]]:
    """Stage 1: split the 学习内容 into topic names + the student's own asks for each."""
    prompt = (NOTES_TOPICS_PROMPT.replace("{subject}", subject)
              .replace("{max_topics}", str(MAX_TOPICS)).replace("{note}", note_text[:4000]))
    data, err = _llm_json(settings, prompt, timeout=120, max_tokens=1500)
    if err:
        errs.append(err)
    if not isinstance(data, dict) or not isinstance(data.get("topics"), list):
        return []
    out: list[tuple[str, list[str]]] = []
    seen: set[str] = set()
    for it in data["topics"][:MAX_TOPICS]:
        if not isinstance(it, dict):
            continue
        name = str(it.get("topic") or "").strip().strip("#").strip()[:40]
        if not name or normalize(name) in seen:
            continue
        seen.add(normalize(name))
        asks = [str(x).strip() for x in (it.get("asks") or []) if str(x).strip()][:10]
        out.append((name, asks))
    return out


def _write_topic_note(settings: dict, subject: str, note_text: str, topic: str, asks: list[str], errs: list):
    """Stage 2: one detailed note for one topic."""
    prompt = (NOTES_TOPIC_PROMPT.replace("{subject}", subject)
              .replace("{topic}", topic)
              .replace("{asks}", "\n".join("- " + a for a in asks) or ("- " + topic))
              .replace("{note}", note_text[:4000]))
    data, err = _llm_json(settings, prompt, timeout=180, max_tokens=3500)
    if err:
        errs.append(f"{topic}: {err}")
    if not isinstance(data, dict) or not str(data.get("note") or "").strip():
        return None
    content = str(data.get("note") or "").strip()
    pts = [str(x).strip() for x in (data.get("points") or []) if str(x).strip()][:6]
    if not pts:
        pts = [line.strip("#-* ").strip()[:40] for line in content.splitlines()
               if line.strip().startswith("## ") and "书中原文" not in line and "我的问题" not in line][:4]
    return {"topic": topic, "note": content, "points": pts}


# ---------------------------------------------------------------------------
# 阅读 / 读书类：不调 AI，原笔记整理一下直接存档
# ---------------------------------------------------------------------------

READING_HINTS = ("阅读", "读书", "看书", "read", "book")


def is_reading_subject(name: Optional[str]) -> bool:
    """学科/类别是阅读、读书…时，学习内容按原笔记存，不让 AI 扩写。"""
    n = str(name or "").strip().lower()
    return any(k in n for k in READING_HINTS)


def _tidy_raw_note(text: str) -> str:
    """原笔记只做排版清理：统一换行、去行尾空白、连续空行压成一行。一个字不改。"""
    t = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    out: list[str] = []
    blanks = 0
    for ln in t.split("\n"):
        ln = ln.rstrip()
        if not ln:
            blanks += 1
            if blanks > 1:
                continue
            out.append("")
        else:
            blanks = 0
            out.append(ln)
    return "\n".join(out).strip()


def _raw_note_topic(note_text: str, task_title: str, date: str) -> str:
    """原笔记的主题名：主题/书名行 > 短的第一行 > 任务名 > 读书笔记 日期。"""
    lines = [ln.strip() for ln in str(note_text or "").splitlines() if ln.strip()]
    if lines:
        m = re.match(r"^#*\s*(?:主题|书名|标题)[:：]\s*(.+)$", lines[0])
        if m and m.group(1).strip():
            return m.group(1).strip()[:28]
        first = re.sub(r"^[#>*\-·•\d.、)）\s]+", "", lines[0]).strip()
        if first and len(first) <= 20 and not re.search(r"[？?。；;，,]$", first):
            return first[:28]
    t = (task_title or "").strip()
    if t:
        return t[:28]
    return f"读书笔记 {date or ''}".strip()


def _save_raw_note(db: DB, sid: int, s: dict, note_text: str, settings: dict) -> dict:
    """阅读/读书类：把原笔记原样整理成一篇主题笔记（source='raw'），全程不调 AI。

    内容只清理排版（换行/空行），不改一个字、不加标题。同一次番茄重跑会替换自己的那篇；
    主题名撞车（同一本书的另一次番茄）时自动加日期、时间后缀，保证每次的原笔记都留着。
    """
    subject_id = s["subject_id"] or db.default_subject_id
    date = s["date"] or _today().isoformat()
    base = _raw_note_topic(note_text, s.get("task_title") or "", date)
    content = _tidy_raw_note(note_text)

    topic = base
    row = db.get_topic_note(subject_id, base)
    if row and row.get("session_id") and row.get("session_id") != sid:
        hm = (s.get("started_at") or "")[11:16].replace(":", "")
        for cand in (f"{base} {date[5:]}", f"{base} {date[5:]} {hm}".strip(), f"{base} {date[5:]} {hm} {sid}".strip()):
            r2 = db.get_topic_note(subject_id, cand)
            if not r2 or not r2.get("session_id") or r2.get("session_id") == sid:
                topic = cand
                break
        else:
            topic = f"{base} {sid}"

    nid = db.upsert_topic_note(subject_id, topic, content, source="raw", session_id=sid)
    # this session's earlier notes (old topic name, or AI notes after a subject switch) are stale
    db.x("DELETE FROM topic_notes WHERE session_id=? AND source IN ('raw','ai') AND id!=?", (sid, nid))

    db.x("UPDATE sessions SET ai_state='done', ai_error='' WHERE id=?", (sid,))
    db.kv_set("notes_job", {"sid": sid, "state": "done", "topics": [topic], "added": 1,
                            "raw": True, "at": now_str()})
    if settings.get("obsidian_auto", True):
        try:
            obsidian_export(db, settings)
        except Exception:
            traceback.print_exc()
    tree = db.knowledge_tree()
    return {"ok": True, "ai": False, "raw": True, "state": "done", "topics": [topic],
            "keywords": [topic], "added": 1, "tree": tree, "points": tree["points"],
            "stats": db.stats()["knowledge"]}


def generate_notes(db: DB, sid: int, settings: Optional[dict] = None) -> dict:
    """Turn one session's 学习内容 into detailed topic notes (topic_notes) + outline points.

    Two stages: (1) split the note into topics (+ the student's own asks per topic),
    (2) write one full note per topic in parallel. The same text the user typed during
    focus is the only input — no separate keyword step.
    Sets sessions.ai_state: running -> done / error (ai_error holds the reason).
    """
    settings = settings or db.get_settings()
    s = db.q1(db.SESSION_SELECT + " WHERE s.id=?", db.SESSION_ARGS + (sid,))
    if not s:
        return {"ok": False, "error": "记录不存在"}
    note_text = (s.get("note") or "").strip()
    if not note_text:
        db.x("UPDATE sessions SET ai_state='', ai_error='' WHERE id=?", (sid,))
        return {"ok": False, "error": "这次没写学习内容，先写点内容（关键词 / 原文 / 问题都行）再生成笔记"}
    with _GEN_GUARD:
        if sid in _GEN_RUNNING:
            return {"ok": True, "ai": False, "state": "running", "topics": [], "added": 0}
        _GEN_RUNNING.add(sid)

    db.x("UPDATE sessions SET ai_state='running', ai_error='' WHERE id=?", (sid,))
    db.kv_set("notes_job", {"sid": sid, "state": "running", "at": now_str()})
    try:
        subject = str(s.get("subject_name") or DEFAULT_SUBJECT)
        # 阅读 / 读书：不扩写，原笔记整理存好（不需要 AI key，也不受 keyword_ai 开关影响）
        if is_reading_subject(subject):
            return _save_raw_note(db, sid, s, note_text, settings)
        if not settings.get("keyword_ai", True):
            msg = "设置里关闭了 AI 生成笔记"
            db.x("UPDATE sessions SET ai_state='error', ai_error=? WHERE id=?", (msg, sid))
            db.kv_set("notes_job", {"sid": sid, "state": "error", "error": msg, "at": now_str()})
            return {"ok": False, "error": msg}
        errs: list[str] = []
        plan = _extract_topics(settings, subject, note_text, errs)
        if not plan:
            msg = errs[-1] if errs else "AI 没能从学习内容里识别出主题"
            db.x("UPDATE sessions SET ai_state='error', ai_error=? WHERE id=?", (msg[:240], sid))
            db.kv_set("notes_job", {"sid": sid, "state": "error", "error": msg[:240], "at": now_str()})
            return {"ok": False, "error": msg}

        # stage 2: write the notes (3 in parallel), keep the plan's order
        from concurrent.futures import ThreadPoolExecutor
        results = []
        with ThreadPoolExecutor(max_workers=3) as ex:
            futs = [ex.submit(_write_topic_note, settings, subject, note_text, kw, asks, errs) for kw, asks in plan]
            for f in futs:
                try:
                    r = f.result()
                except Exception:
                    r = None
                if r:
                    results.append(r)
        if not results:
            msg = errs[-1] if errs else "AI 没有返回可用的笔记"
            db.x("UPDATE sessions SET ai_state='error', ai_error=? WHERE id=?", (msg[:240], sid))
            db.kv_set("notes_job", {"sid": sid, "state": "error", "error": msg[:240], "at": now_str()})
            return {"ok": False, "error": msg}

        subject_id = s["subject_id"] or db.default_subject_id
        created = s["started_at"] or now_str()
        date = s["date"] or _today().isoformat()
        # rebuild this session's AI output: links of this session to old AI points, then orphan points
        db.x("DELETE FROM knowledge_links WHERE session_id=? AND point_id IN (SELECT id FROM knowledge_points WHERE source='ai')", (sid,))
        db.x("DELETE FROM knowledge_points WHERE source='ai' AND id NOT IN (SELECT point_id FROM knowledge_links)")

        # Knowledge tree = one node per note (subject -> topic). No outline "points" any more.
        saved: list[str] = []
        for r in results:
            kw = r["topic"][:40]
            db.upsert_topic_note(subject_id, kw, r["note"], source="ai", session_id=sid)
            saved.append(kw)
        added = len(saved)

        db.x("UPDATE sessions SET ai_state='done', ai_error='' WHERE id=?", (sid,))
        db.kv_set("notes_job", {"sid": sid, "state": "done", "topics": saved, "added": added,
                                "failed": [e for e in errs if ": " in e][:3], "at": now_str()})
        if settings.get("obsidian_auto", True):
            try:
                obsidian_export(db, settings)
            except Exception:
                traceback.print_exc()
        tree = db.knowledge_tree()
        return {"ok": True, "ai": True, "state": "done", "topics": saved, "keywords": saved,
                "added": added, "failed_topics": [e for e in errs if ": " in e][:3],
                "tree": tree, "points": tree["points"], "stats": db.stats()["knowledge"]}
    except Exception as e:
        msg = f"生成失败: {e}"
        try:
            db.x("UPDATE sessions SET ai_state='error', ai_error=? WHERE id=?", (msg[:240], sid))
            db.kv_set("notes_job", {"sid": sid, "state": "error", "error": msg[:240], "at": now_str()})
        except Exception:
            traceback.print_exc()
        return {"ok": False, "error": msg}
    finally:
        with _GEN_GUARD:
            _GEN_RUNNING.discard(sid)


def expand_keywords(db: DB, sid: int, text: Optional[str] = None, settings: Optional[dict] = None) -> dict:
    """Back-compat alias: the old keyword step is merged into the 学习内容 itself."""
    return generate_notes(db, sid, settings)


def autogen_session_notes(db: DB, sid: Optional[int]) -> None:
    """After a focus session is recorded: if it has 学习内容, generate its notes in the background."""
    if not sid:
        return
    try:
        st = db.get_settings()
        s = db.q1("SELECT s.id, s.note, COALESCE(s.ai_state,'') AS ai_state, COALESCE(su.name,'') AS subject_name "
                  "FROM sessions s LEFT JOIN subjects su ON su.id=s.subject_id WHERE s.id=?", (sid,))
        if not s or not (s["note"] or "").strip() or s["ai_state"] in ("done", "skipped", "running"):
            return
        # 阅读/读书类不走 AI，即使设置里关了 AI 笔记也照样自动存原笔记
        if not st.get("keyword_ai", True) and not is_reading_subject(s.get("subject_name")):
            return
        if sid in _GEN_RUNNING:
            return
        threading.Thread(target=lambda: _autogen_worker(db, sid), daemon=True, name=f"pt-notes-{sid}").start()
    except Exception:
        traceback.print_exc()


def _autogen_worker(db: DB, sid: int) -> None:
    try:
        generate_notes(db, sid)
    except Exception:
        traceback.print_exc()


def _safe_name(name: str) -> str:
    s = re.sub(r'[\\/:*?"<>|\r\n\t]+', " ", str(name or "")).strip(" .")
    return (s or "未命名")[:48]


def _obsidian_base(settings: dict) -> Optional[str]:
    vault = (settings.get("obsidian_vault") or "").strip().strip('"')
    if not vault or not os.path.isdir(vault):
        return None
    folder = (settings.get("obsidian_folder") or "").strip("/\\")
    return os.path.join(vault, folder) if folder else vault


def obsidian_uri(settings: dict, rel_path: str = "") -> str:
    vault = (settings.get("obsidian_vault") or "").strip().strip('"')
    vname = os.path.basename(vault.rstrip("/\\"))
    folder = (settings.get("obsidian_folder") or "").strip("/\\")
    prefix = (folder + "/") if folder else ""
    rel = prefix + (rel_path.lstrip("/") if rel_path else "番茄树索引.md")
    return "obsidian://open?vault=" + urllib.parse.quote(vname) + "&file=" + urllib.parse.quote(rel)


def obsidian_export(db: DB, settings: Optional[dict] = None) -> dict:
    """Write knowledge notes, subject hubs, daily logs and an index into the Obsidian vault."""
    settings = settings or db.get_settings()
    folder = (settings.get("obsidian_folder") or "").strip("/\\")
    prefix = (folder + "/") if folder else ""
    base = _obsidian_base(settings)
    if not base:
        return {"ok": False, "error": "没有找到 Obsidian 仓库目录，先在设置里填对路径"}
    stats = db.stats()
    tree = db.knowledge_tree()
    now = now_str()
    written: set[str] = set()
    files = 0

    def write(rel: str, content: str) -> None:
        nonlocal files
        path = os.path.join(base, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(content)
        written.add(os.path.normpath(path))
        files += 1

    def link(rel_no_ext: str, alias: str) -> str:
        return f"[[{prefix}{rel_no_ext}|{alias}]]"

    # ---- per-topic notes (one .md per note; the tree has no outline points any more) ----
    for sub in tree["children"]:
        sname = _safe_name(sub["name"])
        for tp in sub["children"]:
            tname = _safe_name(tp["name"])
            nrow = db.get_topic_note_by_id(tp["note_id"]) if tp.get("note_id") else (
                db.get_topic_note(sub["sid"], tp["name"]) if sub.get("sid") else None)
            content = (nrow.get("content") or "").strip() if nrow else ""
            upd = ((nrow or {}).get("updated_at") or now)
            dates = []
            if nrow and nrow.get("session_id"):
                srow = db.q1("SELECT date FROM sessions WHERE id=?", (nrow["session_id"],))
                if srow and srow.get("date"):
                    dates = [srow["date"]]
            lines = ["---", f"tags: [pomotree, {json.dumps(sub['name'], ensure_ascii=False)}]",
                     f"aliases: [{json.dumps(tp['name'], ensure_ascii=False)}]",
                     f"subject: {json.dumps(sub['name'], ensure_ascii=False)}",
                     f"updated: {upd[:10]}", "---", "",
                     f"# {tp['name']}", "",
                     f"> {sub['name']} · 番茄树笔记 · 更新于 {upd[:16]}", ""]
            if content:
                lines += [content, ""]
            if dates:
                lines += ["## 学习记录", ""] + [f"- {link('日志/' + d, d)}" for d in dates[-8:]] + [""]
            write(f"知识点/{sname}/{tname}.md", "\n".join(lines))

    # ---- subject hubs ----
    for sub in tree["children"]:
        sname = _safe_name(sub["name"])
        st_sub = next((x for x in stats["subjects"] if x["id"] == sub.get("sid")), None)
        hours = round((st_sub["sec"] if st_sub else 0) / 3600, 1)
        lines = ["---", "tags: [pomotree, 学科]", f"aliases: [{json.dumps(sub['name'], ensure_ascii=False)}]",
                 f"updated: {now[:10]}", "---", "",
                 f"# {sub['name']}", "",
                 f"> 番茄树 · 累计 {hours} 小时 · {sub.get('count', 0)} 篇笔记", ""]
        for tp in sub["children"]:
            tname = _safe_name(tp["name"])
            lines.append(f"- {link(f'知识点/{sname}/{tname}', tp['name'])}" + (f" · {(tp.get('note_updated') or '')[:10]}" if tp.get('note_updated') else ""))
        lines.append("")
        write(f"学科/{sname}.md", "\n".join(lines))

    # ---- daily logs ----
    sessions = db.q(db.SESSION_SELECT + " WHERE s.status!='discarded' ORDER BY s.started_at", db.SESSION_ARGS)
    by_date: dict[str, list[dict]] = defaultdict(list)
    for s in sessions:
        by_date[s["date"]].append(s)
    for d, ss in by_date.items():
        lines = ["---", "tags: [pomotree, 日志]", f"date: {d}", "---", "",
                 f"# {d} · 学习日志", "",
                 f"> 合计 {round(sum(x['elapsed_sec'] for x in ss) / 60)} 分钟 · {sum(1 for x in ss if x['status'] == 'completed')} 个完整番茄", ""]
        for x in ss:
            t0 = (x["started_at"] or "")[11:16]
            t1 = (x["ended_at"] or "")[11:16]
            title = x.get("task_title") or x["subject_name"] or "学习"
            sname = _safe_name(x["subject_name"])
            lines.append(f"## {t0}–{t1} · {title}")
            lines.append("")
            partial = "（部分完成）" if x["status"] == "partial" else ""
            lines.append(f"- 学科：{link('学科/' + sname, x['subject_name'])} · {round(x['elapsed_sec'] / 60)} 分钟{partial}")
            # link the notes this session produced (topic_notes.session_id), fallback: old keywords
            topics = [r["topic"] for r in db.q(
                "SELECT topic FROM topic_notes WHERE session_id=? ORDER BY id", (x["id"],))]
            if not topics:
                topics = split_keywords(x.get("keywords") or "")
            if topics:
                lines.append("- 主题：" + "、".join(link("知识点/" + sname + "/" + _safe_name(kw), kw) for kw in topics))
            note_lines = [ln.strip() for ln in (x.get("note") or "").split("\n") if ln.strip()]
            if note_lines:
                lines.append("")
                lines.append("> [!note] 学习笔记")
                for ln in note_lines:
                    if ln.startswith("#"):
                        lines.append("> **" + ln.lstrip("# ").strip() + "**")
                    else:
                        lines.append("> " + ln)
            lines.append("")
        write(f"日志/{d}.md", "\n".join(lines))

    # ---- index (MOC) ----
    lines = ["---", "tags: [pomotree, MOC]", "---", "",
             "# 番茄树 · 学习知识库", "",
             f"> 自动生成于 {now} · 累计 {round(stats['total_sec'] / 3600, 1)} 小时 · {stats['total_pomos']} 个番茄 · "
             f"连续 {stats['streak']} 天 · {stats['knowledge']['total']} 篇笔记", "",
             "## 学科", ""]
    for sub in tree["children"]:
        lines.append(f"- {link('学科/' + _safe_name(sub['name']), sub['name'])} · {sub.get('count', 0)} 篇笔记")
    lines += ["", "## 最近日志", ""]
    for d in sorted(by_date.keys(), reverse=True)[:14]:
        lines.append(f"- {link('日志/' + d, d)}")
    lines.append("")
    write("番茄树索引.md", "\n".join(lines))

    # ---- prune stale generated notes (only inside our own sub folders) ----
    removed = 0
    for sub_dir in ("知识点", "学科", "日志"):
        root = os.path.join(base, sub_dir)
        for dirpath, _dirs, filenames in os.walk(root):
            for fn in filenames:
                fp = os.path.normpath(os.path.join(dirpath, fn))
                if fn.endswith(".md") and fp not in written:
                    try:
                        os.remove(fp)
                        removed += 1
                    except Exception:
                        pass
    info = {"at": now, "files": files, "dir": base}
    db.kv_set("obsidian_last_export", info)
    return {"ok": True, "dir": base, "files": files, "removed": removed, "index": "番茄树索引.md", "at": now}


# ---------------------------------------------------------------------------
# demo data generator (used for screenshots / first-run preview)
# ---------------------------------------------------------------------------

def seed_demo(db: DB, days: int = 24) -> dict:
    import random
    rnd = random.Random(20261221)
    for name, color in [("计算机网络", "#5b9dff"), ("软件工程", "#3ddc97"), ("算法", "#ffb347"),
                        ("分布式系统", "#a78bfa"), ("英语六级", "#f472b6")]:
        db.add_subject(name, color)
    subj = {s["name"]: s["id"] for s in db.list_subjects()}

    g1 = db.add_goal({"title": "计网期中复习", "note": "Top-Down 1-5 章 + 往年卷", "deadline": (_today() + _dt.timedelta(days=26)).isoformat()})
    g2 = db.add_goal({"title": "六级 12 月考试", "note": "每天听力 20min + 真题阅读", "deadline": (_today() + _dt.timedelta(days=5)).isoformat()})
    g3 = db.add_goal({"title": "寒假实习 · C++ 后端", "note": "memory-pool v2 + 八股", "deadline": (_today() + _dt.timedelta(days=70)).isoformat()})

    tasks = [
        ("计网 第 4 章 网络层", "计算机网络", g1, 6, "open", None),
        ("计网往年卷 2021 第一套", "计算机网络", g1, 4, "open", (_today() + _dt.timedelta(days=2)).isoformat()),
        ("软工 需求工程网课", "软件工程", None, 3, "open", None),
        ("LeetCode 每日 2 题", "算法", None, 2, "open", None),
        ("六级听力真题 2 套", "英语六级", g2, 3, "open", (_today() + _dt.timedelta(days=1)).isoformat()),
        ("GFS 论文精读", "分布式系统", None, 3, "open", None),
        ("memory-pool v2 设计", "算法", g3, 5, "done", None),
    ]
    tid = {}
    for title, sname, gid, est, status, due in tasks:
        t = db.add_task({"title": title, "subject_id": subj[sname], "goal_id": gid, "est_pomos": est, "due_date": due})
        tid[title] = t
        if status == "done":
            db.update_task(t, {"status": "done"})

    notes_pool = {
        "计算机网络": [
            "# TCP 拥塞控制\n- 慢启动：cwnd 每 RTT 翻倍\n- 拥塞避免：每 RTT 加 1 MSS\n- 快重传：3 个冗余 ACK 立即重传\n- 快恢复：ssthresh 减半后线性增长",
            "# 网络层\n【IP 分片】\n- 标识、标志位 DF/MF、片偏移以 8 字节为单位\n- TTL 每经过一跳减 1，为 0 丢弃并回 ICMP 超时\n# NAT\n- 私有地址 10/8、172.16/12、192.168/16\n- NAPT 用端口号区分内网主机",
            "# 运输层\n- UDP 无连接，首部 8 字节\n- TCP 首部 20 字节起，含序号/确认号/窗口/标志\n- rwnd 是接收方窗口，cwnd 是发送方拥塞窗口",
            "# 应用层\n- DNS 递归查询 vs 迭代查询\n- HTTP/1.1 默认 keep-alive\n- CDN 把内容缓存到离用户近的边缘节点",
        ],
        "软件工程": [
            "# 需求工程\n- 功能需求 vs 非功能需求\n- 用例图三要素：参与者、用例、系统边界\n- 需求优先级用 MoSCoW：Must/Should/Could/Won't",
            "# 设计原则\n- 单一职责：一个类只有一个变化原因\n- 开闭原则：对扩展开放，对修改关闭\n- 依赖倒置：依赖抽象而不是实现",
        ],
        "算法": [
            "# 动态规划\n- 0-1 背包：dp[j] 逆序遍历避免重复选\n- 最长公共子序列状态转移看 s1[i-1]==s2[j-1]\n- 状态设计的关键是「无后效性」",
            "# 图论\n- Dijkstra 不能处理负权边\n- 拓扑排序：入度为 0 入队，判环看输出数量\n- 并查集路径压缩后近似 O(1)",
        ],
        "分布式系统": [
            "# GFS\n- 单 Master + 多个 ChunkServer，块大小 64MB\n- 主备切换靠租约 lease\n- 追加写而不是随机写，是为了把随机 IO 变顺序 IO",
            "# Raft\n- 领导者选举：任期号大的赢\n- 日志复制需要多数派确认\n- 脑裂靠多数派投票避免",
        ],
        "英语六级": [
            "# 听力\n- 讲座题先看题干关键词再听\n- 转折句 but/however 后面是考点\n- 数字题注意十几和几十的读音区分",
            "# 阅读\n- 段落匹配先读题干圈定位词\n- 选词填空先判断词性",
        ],
    }
    now = _dt.datetime.now()
    n = 0
    for d_off in range(days, -1, -1):
        day = now - _dt.timedelta(days=d_off)
        # some rest days (always keep the last 5 days active for a realistic streak)
        if rnd.random() < 0.18 and d_off > 5:
            continue
        count = rnd.choice([1, 2, 2, 3, 3, 4, 5])
        if d_off == 0:
            count = 2
        hour = 10
        for _ in range(count):
            sname = rnd.choice(list(notes_pool.keys()))
            tnames = [t for t in tasks if t[1] == sname]
            task_title = rnd.choice(tnames)[0] if tnames else None
            minutes = 25
            start = day.replace(hour=hour, minute=rnd.choice([0, 5, 12, 30]), second=0, microsecond=0)
            if start > now:
                start = now - _dt.timedelta(minutes=25)
            note = rnd.choice(notes_pool[sname])
            if rnd.random() < 0.3:
                note = note.split("\n")[0] + "\n" + "\n".join(note.split("\n")[1:3])
            if d_off == 0 and sname == "计算机网络":
                # fresh knowledge written today (so "本周新增" is meaningful)
                note = "# 传输层\n- 滑动窗口：rwnd 由接收方在首部通告\n- 零窗口时发送方启动持续计时器\n- Nagle 算法攒小包，延迟确认最多等 500ms"
                task_title = "计网 第 4 章 网络层"
            db.add_session({
                "started_ts": start.timestamp(), "ended_at": now_str(start.timestamp() + minutes * 60),
                "duration_sec": minutes * 60, "elapsed_sec": minutes * 60 + rnd.choice([0, 0, 0, 60, 120]),
                "status": "completed", "subject_id": subj[sname],
                "task_id": tid.get(task_title), "note": note,
            })
            hour += 1
            n += 1
            if hour > 21:
                break
    # today's in-progress note-free session
    st = now - _dt.timedelta(minutes=40)
    db.add_session({"started_ts": st.timestamp(), "elapsed_sec": 1500, "duration_sec": 1500, "status": "partial",
                    "subject_id": subj["计算机网络"], "task_id": tid["计网 第 4 章 网络层"], "note": ""})
    db.rebuild_knowledge()
    return {"sessions": n}
