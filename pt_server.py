# -*- coding: utf-8 -*-
"""PomoTree local API server.

Runs an HTTP server on 127.0.0.1 that serves both the static front-end (web/)
and the JSON API under /api.  The desktop app (app.py) embeds this server so
the pywebview windows and a normal browser both talk to exactly the same API.
"""
from __future__ import annotations

import datetime as _dt
import json
import mimetypes
import os
import re
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import pt_core
from pt_core import DB, TimerEngine

APP_DIR = os.path.dirname(os.path.abspath(__file__))
WEB_DIR = os.path.join(APP_DIR, "web")


class APIServer:
    def __init__(self, db: DB, engine: TimerEngine, web_dir: str = WEB_DIR, port: int = 0, host: str = "127.0.0.1"):
        self.db = db
        self.engine = engine
        self.web_dir = web_dir
        self.port = port
        server_ref = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, fmt, *args):  # silence request log
                pass

            # ---- plumbing -------------------------------------------------
            def _send(self, status: int, body: bytes, ctype: str, extra: dict | None = None):
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("Access-Control-Allow-Origin", "*")
                for k, v in (extra or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                try:
                    self.wfile.write(body)
                except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
                    pass

            def _json(self, status: int, payload):
                self._send(status, json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8"),
                           "application/json; charset=utf-8")

            def _body(self):
                try:
                    n = int(self.headers.get("Content-Length") or 0)
                except ValueError:
                    n = 0
                if n <= 0:
                    return {}
                raw = self.rfile.read(n)
                try:
                    return json.loads(raw.decode("utf-8") or "{}")
                except Exception:
                    return {}

            # ---- verbs ----------------------------------------------------
            def do_OPTIONS(self):
                self._send(204, b"", "text/plain", {"Access-Control-Allow-Methods": "GET,POST,PATCH,PUT,DELETE,OPTIONS",
                                                    "Access-Control-Allow-Headers": "Content-Type"})

            def do_GET(self):
                self._handle("GET")

            def do_POST(self):
                self._handle("POST")

            def do_PATCH(self):
                self._handle("PATCH")

            def do_PUT(self):
                self._handle("PUT")

            def do_DELETE(self):
                self._handle("DELETE")

            # ---- routing --------------------------------------------------
            def _handle(self, method: str):
                parsed = urlparse(self.path)
                path = parsed.path
                query = parse_qs(parsed.query)
                try:
                    if not path.startswith("/api/"):
                        return self._static(path)
                    srv = server_ref
                    body = self._body() if method in ("POST", "PATCH", "PUT") else {}
                    status, payload = srv.dispatch(method, path[len("/api/"):], query, body)
                    self._json(status, payload)
                except ValueError as e:
                    self._json(400, {"error": str(e)})
                except Exception as e:  # keep the server alive on any bug
                    traceback.print_exc()
                    self._json(500, {"error": f"{type(e).__name__}: {e}"})

            def _static(self, path: str):
                if path in ("/", "/index.html"):
                    rel = "index.html"
                elif path in ("/float", "/float.html"):
                    rel = "float.html"
                else:
                    rel = path.lstrip("/")
                full = os.path.normpath(os.path.join(server_ref.web_dir, rel))
                if not full.startswith(os.path.normpath(server_ref.web_dir)) or not os.path.isfile(full):
                    return self._send(404, b"not found", "text/plain; charset=utf-8")
                ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
                if ctype.startswith("text/") or ctype in ("application/javascript", "application/json", "image/svg+xml"):
                    ctype += "; charset=utf-8"
                with open(full, "rb") as f:
                    self._send(200, f.read(), ctype)

        self.httpd = ThreadingHTTPServer((host, port), Handler)
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        self.thread: threading.Thread | None = None

    # ---- lifecycle --------------------------------------------------------
    def _write_port_file(self) -> None:
        """Let local AI agents discover this instance: <data dir>/server.json.

        The desktop app binds port 0 (random) and may run without a console
        (pythonw), so the port is not observable otherwise. Agents read this
        file, then confirm with GET /api/ping (pid may be stale after a crash).
        """
        try:
            info = {"app": "pomotree", "port": self.port, "pid": os.getpid(),
                    "base": f"http://127.0.0.1:{self.port}",
                    "started_at": time.time(), "db": self.db.path}
            p = os.path.join(os.path.dirname(os.path.abspath(self.db.path)), "server.json")
            with open(p, "w", encoding="utf-8") as f:
                json.dump(info, f, ensure_ascii=False, indent=2)
        except Exception:
            pass  # discovery is best-effort; never block startup

    def start(self) -> int:
        self.thread = threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.2},
                                       daemon=True, name="pomotree-http")
        self.thread.start()
        self._write_port_file()
        return self.port

    def stop(self) -> None:
        try:
            self.httpd.shutdown()
            self.httpd.server_close()
        except Exception:
            pass

    # ---- dispatch ---------------------------------------------------------
    def dispatch(self, method: str, route: str, query: dict, body: dict):
        db, engine = self.db, self.engine
        parts = [p for p in route.split("/") if p]
        head = parts[0] if parts else ""
        tail = parts[1] if len(parts) > 1 else ""
        arg = parts[2] if len(parts) > 2 else ""
        nxt = parts[3] if len(parts) > 3 else ""
        q1 = lambda k, d=None: (query.get(k) or [d])[0]

        # ---------- state ----------
        if head == "ping":
            return 200, {"ok": True, "app": "pomotree", "time": time.time()}

        if head == "state" and method == "GET":
            st = engine.state()
            ev = int(q1("ev", "0") or 0)
            today = _dt.date.today().isoformat()
            row = db.q1("SELECT COALESCE(SUM(elapsed_sec),0) AS sec FROM sessions WHERE date=? AND status!='discarded'", (today,))
            pomos = db.q1("SELECT COUNT(*) AS n FROM sessions WHERE date=? AND status='completed'", (today,))
            return 200, {
                "timer": st,
                "events": engine.events_since(ev) if ev else [],
                "today": {"sec": row["sec"] or 0, "pomos": pomos["n"] or 0,
                          "goal_min": int(engine.settings.get("daily_goal_min") or 120)},
                "settings": engine.settings,
                "data_dir": db.path,
                "pending_summary": db.pending_summary(),
                "notes_job": db.kv_get("notes_job"),
                "server_time": time.time(),
            }

        # ---------- timer commands ----------
        if head == "timer" and method == "POST":
            tn = body.get("_action") or ""
            act = tail
            if act in ("start", "pause", "resume", "toggle", "skip", "abandon", "reset"):
                fn = {"start": engine.start, "pause": engine.pause, "resume": engine.start,
                      "toggle": engine.toggle, "skip": engine.skip, "abandon": engine.abandon,
                      "reset": engine.reset}[act]
                return 200, {"timer": fn()}
            if act == "context":
                return 200, {"timer": engine.set_context(body)}
            raise ValueError(f"unknown timer action {act}")

        if head == "settings":
            if method == "GET":
                return 200, {"settings": db.get_settings()}
            if method == "POST":
                # allow non-default keys used by optional integrations
                extra_keys = ("obsidian_vault", "obsidian_folder")
                extra = {k: str(body[k]) for k in extra_keys if k in body}
                s = db.save_settings({k: v for k, v in body.items() if k not in extra_keys})
                if extra:
                    s.update(extra)
                    db.kv_set("settings", s)
                engine.apply_settings()
                return 200, {"settings": s}

        # ---------- stats ----------
        if head == "stats" and method == "GET":
            return 200, db.stats()

        # ---------- focus report (M1) ----------
        if head == "focus" and tail == "report" and method == "GET":
            sid = int(q1("session_id", "0") or 0)
            return 200, {"report": db.get_focus_report(sid)}

        # ---------- sessions ----------
        if head == "sessions":
            # /api/sessions/<id>/notes           -> generate detailed notes from the session's 学习内容
            # /api/sessions/<id>/notes/dismiss   -> hide the completion card without generating
            # /api/sessions/<id>/keywords        -> old name, now identical to /notes
            if method == "POST" and arg == "notes" and tail:
                if nxt == "dismiss":
                    db.x("UPDATE sessions SET ai_state='skipped', ai_error='' WHERE id=?", (int(tail),))
                    return 200, {"ok": True}
                return 200, pt_core.generate_notes(db, int(tail), settings=db.get_settings())
            if method == "POST" and arg == "keywords" and tail:
                return 200, pt_core.generate_notes(db, int(tail), settings=db.get_settings())
            if method == "GET":
                return 200, {"sessions": db.list_sessions(date=q1("date"), limit=int(q1("limit", "100") or 100),
                                                          offset=int(q1("offset", "0") or 0))}
            if method == "POST":
                # manual backfill: allow minutes or explicit start/end
                data = dict(body)
                if "minutes" in data:
                    mins = float(data.pop("minutes") or 0)
                    if mins <= 0 or mins > 600:
                        raise ValueError("minutes 超出范围")
                    end_ts = data.pop("ended_ts", None) or time.time()
                    data["started_ts"] = end_ts - mins * 60
                    data["elapsed_sec"] = int(mins * 60)
                    data["duration_sec"] = int(mins * 60)
                data["status"] = data.get("status") or "manual"
                sid = db.add_session(data)
                return 200, {"id": sid, "sessions": db.list_sessions(date=q1("date"), limit=100)}
            if method == "PATCH" and tail:
                ok = db.update_session(int(tail), body)
                return 200, {"ok": ok}
            if method == "DELETE" and tail:
                return 200, {"ok": db.delete_session(int(tail))}

        # ---------- subjects ----------
        if head == "subjects":
            if method == "GET":
                return 200, {"subjects": db.list_subjects()}
            if method == "POST":
                return 200, {"subject": db.add_subject(body.get("name"), body.get("color"))}
            if method == "PATCH" and tail:
                return 200, {"subject": db.update_subject(int(tail), body)}
            if method == "DELETE" and tail:
                force = q1("force", "0") in ("1", "true")
                return 200, {"ok": db.delete_subject(int(tail), force=force)}

        # ---------- tasks ----------
        if head == "tasks":
            if method == "GET":
                return 200, {"tasks": db.list_tasks()}
            if method == "POST":
                tid = db.add_task(body)
                return 200, {"id": tid, "tasks": db.list_tasks()}
            if method == "PATCH" and tail:
                return 200, {"ok": db.update_task(int(tail), body), "tasks": db.list_tasks()}
            if method == "DELETE" and tail:
                return 200, {"ok": db.delete_task(int(tail)), "tasks": db.list_tasks()}

        # ---------- goals ----------
        if head == "goals":
            if method == "GET":
                return 200, {"goals": db.list_goals()}
            if method == "POST":
                gid = db.add_goal(body)
                return 200, {"id": gid, "goals": db.list_goals()}
            if method == "PATCH" and tail:
                return 200, {"ok": db.update_goal(int(tail), body), "goals": db.list_goals()}
            if method == "DELETE" and tail:
                return 200, {"ok": db.delete_goal(int(tail)), "goals": db.list_goals()}

        # ---------- knowledge ----------
        if head == "knowledge":
            if method == "GET" and not tail:
                tree = db.knowledge_tree()
                st = db.stats()["knowledge"]
                return 200, {"tree": tree, "points": tree["points"], "stats": st}
            if tail == "rebuild" and method == "POST":
                res = db.rebuild_knowledge()
                tree = db.knowledge_tree()
                return 200, {"result": res, "tree": tree, "points": tree["points"], "stats": db.stats()["knowledge"]}
            if tail == "point" and method == "POST":
                pid = db.add_knowledge_point(body)
                tree = db.knowledge_tree()
                return 200, {"id": pid, "tree": tree, "points": tree["points"], "stats": db.stats()["knowledge"]}
            if tail == "point" and method == "DELETE" and arg:
                return 200, {"ok": db.delete_point(int(arg))}
            if tail == "review" and method == "POST":
                ok = db.review_point(int(body.get("id") or 0), body.get("mastered"))
                return 200, {"ok": ok}
            if tail == "note" and method == "GET":
                sid_ = int(q1("subject_id", "0") or 0)
                topic = q1("topic", "") or ""
                row = db.get_topic_note(sid_, topic)
                if not row:
                    return 200, {"ok": False, "error": "这个主题还没有笔记"}
                pts = db.q("SELECT * FROM knowledge_points WHERE subject_id=? AND topic=? ORDER BY id", (sid_, row["topic"]))
                return 200, {"ok": True, "note": row, "points": pts}
            if tail == "note" and method == "POST":
                sid_ = int(body.get("subject_id") or 0)
                topic = (body.get("topic") or "").strip()
                if not sid_ or not topic:
                    raise ValueError("subject_id 和 topic 必填")
                nid = db.upsert_topic_note(sid_, topic, (body.get("content") or "").strip(), source="manual")
                if body.get("obsidian_now") and db.get_settings().get("obsidian_auto", True):
                    try:
                        pt_core.obsidian_export(db)
                    except Exception:
                        traceback.print_exc()
                tree = db.knowledge_tree()
                return 200, {"ok": True, "id": nid, "tree": tree, "points": tree["points"], "stats": db.stats()["knowledge"]}
            if tail == "note" and method == "DELETE" and arg:
                nrow = db.get_topic_note_by_id(int(arg))
                ok = bool(nrow) and db.delete_topic_note(int(arg))
                if ok and db.get_settings().get("obsidian_auto", True):
                    try:
                        pt_core.obsidian_export(db)
                    except Exception:
                        traceback.print_exc()
                tree = db.knowledge_tree()
                return 200, {"ok": ok, "tree": tree, "points": tree["points"], "stats": db.stats()["knowledge"]}

        if head == "keywords" and tail == "expand" and method == "POST":
            return 200, pt_core.expand_keywords(db, int(body.get("session_id") or 0), settings=db.get_settings())

        # ---------- obsidian ----------
        if head == "obsidian":
            if tail == "status" and method == "GET":
                stt = db.get_settings()
                info = db.kv_get("obsidian_last_export") or {}
                base = pt_core._obsidian_base(stt)
                return 200, {"ok": bool(base), "dir": base, "vault": stt.get("obsidian_vault"),
                             "folder": stt.get("obsidian_folder"), "exists": bool(base), "last": info,
                             "auto": bool(stt.get("obsidian_auto", True))}
            if tail == "export" and method == "POST":
                res = pt_core.obsidian_export(db, db.get_settings())
                return 200, res
            if tail == "open" and method == "POST":
                conf = db.get_settings()
                rel = body.get("path") or ""
                uri = pt_core.obsidian_uri(conf, rel)
                opened = False
                if sys.platform == "win32":
                    try:
                        os.startfile(uri)  # type: ignore[attr-defined]
                        opened = True
                    except Exception:
                        opened = False
                return 200, {"ok": opened, "uri": uri}

        # ---------- ai ----------
        if head == "ai" and tail in ("organize", "notes") and method == "POST":
            # generate detailed notes for sessions whose 学习内容 hasn't been turned into notes yet
            scope = body.get("scope") or "today"
            if scope == "session" and body.get("session_id"):
                ids = [int(body["session_id"])]
            elif scope == "week":
                monday = _dt.date.today() - _dt.timedelta(days=_dt.date.today().weekday())
                rows = db.q("SELECT id FROM sessions WHERE date>=? AND trim(COALESCE(note,''))!='' AND status!='discarded' AND COALESCE(ai_state,'')!='done'", (monday.isoformat(),))
                ids = [r["id"] for r in rows]
            elif scope == "all":
                rows = db.q("SELECT id FROM sessions WHERE trim(COALESCE(note,''))!='' AND status!='discarded' AND COALESCE(ai_state,'')!='done'")
                ids = [r["id"] for r in rows]
            else:
                rows = db.q("SELECT id FROM sessions WHERE date=? AND trim(COALESCE(note,''))!='' AND status!='discarded' AND COALESCE(ai_state,'')!='done'",
                            (_dt.date.today().isoformat(),))
                ids = [r["id"] for r in rows]
            ids = sorted(ids, reverse=True)[:5]
            done, failed, topics, added = 0, 0, [], 0
            for sid in ids:
                r = pt_core.generate_notes(db, sid, settings=db.get_settings())
                if r.get("ok") and r.get("state") == "done":
                    done += 1
                    topics += r.get("topics") or []
                    added += r.get("added") or 0
                elif not r.get("ok"):
                    failed += 1
            tree = db.knowledge_tree()
            resp = {"ok": done > 0 or (not ids), "done": done, "failed": failed, "topics": topics, "added": added,
                    "tree": tree, "points": tree["points"], "stats": db.stats()["knowledge"]}
            if failed and done == 0:
                resp["error"] = "生成失败（看设置里的 AI 接口和 Key）"
            return 200, resp

        if head == "export" and method == "GET":
            return 200, db.export_all()

        raise ValueError(f"no route for {method} /api/{route}")


# ---------------------------------------------------------------------------
# standalone mode: python pt_server.py --port 8765 [--demo]
# ---------------------------------------------------------------------------

def run_standalone(argv: list[str]) -> None:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--demo", action="store_true", help="seed demo data if the database is empty")
    ap.add_argument("--data", default=None, help="data directory (overrides POMOTREE_DATA)")
    args = ap.parse_args(argv)
    if args.data:
        pt_core.DATA_DIR = args.data
        pt_core.DB_PATH = os.path.join(args.data, "pomotree.db")
    db = DB(pt_core.DB_PATH)
    if args.demo:
        if not db.q("SELECT 1 FROM sessions LIMIT 1"):
            print("seeding demo data ...", flush=True)
            print(pt_core.seed_demo(db), flush=True)
    engine = TimerEngine(db)
    srv = APIServer(db, engine, port=args.port)
    srv._write_port_file()
    print(f"PomoTree server: http://127.0.0.1:{srv.port}/  (db={db.path})", flush=True)
    srv.httpd.serve_forever()


if __name__ == "__main__":
    run_standalone(sys.argv[1:])
