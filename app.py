# -*- coding: utf-8 -*-
"""PomoTree desktop app — pywebview launcher (main window + always-on-top float pill)."""
from __future__ import annotations

import argparse
import ctypes
import json
import os
import sys
import threading
import time
import traceback

import webview

import pt_core
from pt_core import DB, TimerEngine
import pt_focus
from pt_server import APIServer

APP_DIR = os.path.dirname(os.path.abspath(__file__))
FLOAT_W, FLOAT_H = 360, 88
ICON_PATH = os.path.join(APP_DIR, "assets", "pomotree.ico")
_ICON_KEEPALIVE: list = []

user32 = ctypes.windll.user32 if sys.platform == "win32" else None


def apply_window_icon(win, path: str = ICON_PATH) -> None:
    """Give a pywebview window the PomoTree tomato icon (taskbar / Alt-Tab / title bar).

    Win32 only: LoadImage + WM_SETICON (posted, so it never blocks on the UI thread).
    Do NOT assign win.native.Icon from here: after_start / loaded run on Python threads and
    the WinForms Form.Icon setter marshals onto the UI thread — in practice it deadlocked the
    window's message loop (SendMessageTimeout on the window then returned 0).
    """
    if sys.platform != "win32" or not os.path.exists(path):
        return
    h = _hwnd(win)
    if not h:
        return
    try:
        u = ctypes.windll.user32
        u.LoadImageW.restype = ctypes.c_void_p
        u.LoadImageW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint,
                                 ctypes.c_int, ctypes.c_int, ctypes.c_uint]
        for which, metric in ((1, 11), (0, 49)):   # ICON_BIG/SM_CXICON, ICON_SMALL/SM_CXSMICON
            sz = u.GetSystemMetrics(metric) or (32 if which == 1 else 16)
            hicon = u.LoadImageW(None, path, 1, sz, sz, 0x10)   # IMAGE_ICON, LR_LOADFROMFILE
            if hicon:
                u.PostMessageW(h, 0x0080, which, hicon)     # WM_SETICON
                _ICON_KEEPALIVE.append(hicon)
    except Exception:
        pass


def set_app_user_model_id() -> None:
    """Own taskbar identity (otherwise pythonw.exe groups under Python's icon/name)."""
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("PomoTree.StudyTimer.App")
    except Exception:
        pass


def _hwnd(win) -> int | None:
    """HWND of a pywebview Window.

    `win.native` is the WinForms form; its `.Handle` is a .NET IntPtr, and on
    pythonnet 3 plain `int(IntPtr)` can fail — use ToInt64(). If that still
    yields nothing, fall back to finding the top-level window by its title.
    """
    if win is None or sys.platform != "win32":
        return None
    try:
        h = win.native.Handle
        val = None
        if isinstance(h, int):
            val = h
        else:
            for conv in ("ToInt64", "ToInt32"):
                try:
                    val = int(getattr(h, conv)())
                    break
                except Exception:
                    continue
        if val:
            return val
    except Exception:
        pass
    try:
        title = getattr(win, "title", None)
        if title:
            h = ctypes.windll.user32.FindWindowW(None, str(title))
            if h:
                return int(h)
    except Exception:
        pass
    return None


def _dpi_scale(hwnd: int) -> float:
    try:
        s = ctypes.windll.user32.GetDpiForWindow(ctypes.c_void_p(int(hwnd))) / 96.0
        return s if s > 0 else 1.0
    except Exception:
        return 1.0


def get_window_bounds(win, fallback=(0, 0, 0, 0)) -> dict:
    """Logical (CSS px) window rectangle; fallback when the handle is unavailable."""
    h = _hwnd(win)
    if not h:
        return {"x": fallback[0], "y": fallback[1], "width": fallback[2], "height": fallback[3]}
    scale = _dpi_scale(h) or 1.0
    try:
        import ctypes.wintypes as wt
        r = wt.RECT()
        if not ctypes.windll.user32.GetWindowRect(ctypes.c_void_p(h), ctypes.byref(r)):
            return {"x": fallback[0], "y": fallback[1], "width": fallback[2], "height": fallback[3]}
        return {"x": r.left / scale, "y": r.top / scale,
                "width": (r.right - r.left) / scale, "height": (r.bottom - r.top) / scale}
    except Exception:
        return {"x": fallback[0], "y": fallback[1], "width": fallback[2], "height": fallback[3]}


def set_window_bounds(win, x, y, width, height) -> dict:
    """Move/resize with the Win32 API (physical px = logical * dpi scale)."""
    h = _hwnd(win)
    if not h:
        return {"ok": False, "error": "window handle not found"}
    scale = _dpi_scale(h) or 1.0
    try:
        ctypes.windll.user32.SetWindowPos(ctypes.c_void_p(h), None, int(x * scale), int(y * scale),
                                          int(width * scale), int(height * scale), 0x0004 | 0x0010)
        return {"ok": True}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def round_corners(win, pref: int = 2) -> None:
    """DWMWA_WINDOW_CORNER_PREFERENCE (Win11): 2 = round."""
    try:
        h = _hwnd(win)
        if h:
            val = ctypes.c_int(pref)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(h, 33, ctypes.byref(val), ctypes.sizeof(val))
    except Exception:
        pass


def fix_taskbar_minimize(win) -> None:
    """让任务栏按钮点击能最小化窗口（pywebview issue #1357）。

    frameless=True 使 WinForms 设 FormBorderStyle.None，剥掉
    WS_CAPTION|WS_SYSMENU|WS_MINIMIZEBOX。Explorer 点任务栏按钮时先检查
    WS_MINIMIZEBOX 才发最小化命令——缺位时点击前台窗口的任务栏按钮毫无反应
    （PostMessage SC_MINIMIZE 不受此影响，所以不能用它验证）。
    补回 WS_MINIMIZEBOX|WS_SYSMENU 不会带回标题栏（无 WS_CAPTION 就不绘制）。
    幂等；WinForms 重建句柄/UpdateStyles 可能抹掉补位，故在 loaded、
    after_start、open_main、最大化切换后都重补一次。
    """
    if sys.platform != "win32":
        return
    h = _hwnd(win)
    if not h:
        return
    try:
        u = ctypes.windll.user32
        u.GetWindowLongW.restype = ctypes.c_long
        u.GetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int]
        u.SetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_long]
        style = u.GetWindowLongW(ctypes.c_void_p(h), -16) & 0xFFFFFFFF
        wanted = style | 0x00020000 | 0x00080000   # WS_MINIMIZEBOX | WS_SYSMENU
        if wanted != style:
            u.SetWindowLongW(ctypes.c_void_p(h), -16, wanted)
    except Exception:
        pass


_SINGLETON_HANDLE = None


def acquire_single_instance() -> bool:
    """Named Win32 mutex: returns False when another PomoTree instance is already running.

    NOTE: must use use_last_error=True + ctypes.get_last_error(); calling
    kernel32.GetLastError() directly is unreliable through ctypes (it returns 0
    because ctypes clears/saves the error per-call), which silently defeats the guard.
    """
    global _SINGLETON_HANDLE
    if sys.platform != "win32":
        return True
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateMutexW.restype = ctypes.c_void_p
        k32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
        _SINGLETON_HANDLE = k32.CreateMutexW(None, False, "Local\\PomoTree_App_Singleton")
        if not _SINGLETON_HANDLE:
            return True
        return ctypes.get_last_error() != 183  # ERROR_ALREADY_EXISTS
    except Exception:
        return True


def focus_existing_window(title: str = "番茄树 · PomoTree") -> None:
    if sys.platform != "win32":
        return
    try:
        u = ctypes.windll.user32
        h = u.FindWindowW(None, title)
        if h:
            u.ShowWindow(h, 9)       # SW_RESTORE
            u.SetForegroundWindow(h)
    except Exception:
        pass


class HotkeyThread(threading.Thread):
    """Global Ctrl+Alt+P -> toggle timer (Windows)."""

    def __init__(self, engine: TimerEngine):
        super().__init__(daemon=True, name="pomotree-hotkey")
        self.engine = engine

    def run(self) -> None:
        if sys.platform != "win32":
            return
        try:
            MOD_ALT, MOD_CONTROL, MOD_NOREPEAT = 0x1, 0x2, 0x4000
            VK_P = 0x50
            u = ctypes.windll.user32
            if not u.RegisterHotKey(None, 77, MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, VK_P):
                return
            import ctypes.wintypes as wt
            msg = wt.MSG()
            while u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == 0x0312:  # WM_HOTKEY
                    try:
                        self.engine.toggle()
                    except Exception:
                        pass
        except Exception:
            pass


class MainApi:
    """JS bridge for the main window."""

    def __init__(self, app: "PomoApp"):
        self._app = app

    # window controls -------------------------------------------------------
    def win_ctl(self, action: str):
        w = self._app.main_win
        if w is None:
            return {"ok": False}
        try:
            if action == "minimize":
                w.minimize()
            elif action == "maximize":
                if self._app.maximized:
                    w.restore()
                else:
                    w.maximize()
                self._app.maximized = not self._app.maximized
                fix_taskbar_minimize(w)
                return {"ok": True, "maximized": self._app.maximized}
            elif action == "close":
                self._app.quit()
        except Exception as e:
            return {"ok": False, "error": str(e)}
        return {"ok": True}

    def get_bounds(self):
        return get_window_bounds(self._app.main_win, (0, 0, 1240, 800))

    def set_bounds(self, x, y, width, height):
        return set_window_bounds(self._app.main_win, x, y, width, height)

    # float window ----------------------------------------------------------
    def float_show(self, val=True):
        if val == "toggle":
            show = not self._app.float_visible
        else:
            show = bool(val)
        self._app.set_float_visible(show)
        return {"ok": True, "visible": show}

    def float_set(self, val=True):
        return self.float_show(val)

    def float_hide(self):
        self._app.set_float_visible(False, persist=True)
        return {"ok": True}

    def open_main(self):
        self._app.open_main()
        return {"ok": True}


class PomoApp:
    def __init__(self, db: DB, engine: TimerEngine, port: int):
        self.db = db
        self.engine = engine
        self.port = port
        self.base = f"http://127.0.0.1:{port}"
        self.main_win = None
        self.float_win = None
        self.maximized = False
        self.api = MainApi(self)

    @property
    def float_visible(self) -> bool:
        return self.float_win is not None and self._float_shown

    def _create_float(self):
        settings = self.db.get_settings()
        sw = user32.GetSystemMetrics(0) if user32 else 1600
        sh = user32.GetSystemMetrics(1) if user32 else 900
        scale = 1.0
        try:
            scale = ctypes.windll.user32.GetDpiForSystem() / 96.0 or 1.0
        except Exception:
            pass
        lx = int(sw / scale - FLOAT_W - 24)
        y = 28
        # Solid window (not transparent): WebView2 repaints a resized transparent window white,
        # which left a white box behind the card. The page draws one rounded card that fills the
        # window and matches this background colour, so no leftover box is left around it.
        winbg = {"light": "#f1efe8", "moss": "#0b0d10", "dark": "#120e09"}.get(settings.get("theme"), "#120e09")
        self.float_win = webview.create_window(
            "番茄树悬浮窗", url=f"{self.base}/float",
            width=FLOAT_W, height=FLOAT_H, x=max(0, lx), y=y,
            frameless=True, easy_drag=False, on_top=True, resizable=False,
            min_size=(240, 80),           # pywebview default min height is 100 → would block the 88px pill
            transparent=False, background_color=winbg,
            # focus=True: the panel has inputs, so the window must be able to take keyboard
            # focus when clicked (focus=False adds WS_EX_NOACTIVATE and typing would be ignored).
            shadow=False, focus=True, js_api=FloatApi(self),
        )
        self._float_shown = True
        try:
            self.float_win.events.loaded += lambda: (round_corners(self.float_win, 2),
                                                      apply_window_icon(self.float_win))
        except Exception:
            pass
        return self.float_win

    def set_float_visible(self, show: bool, persist: bool = False):
        if persist:
            self.db.save_settings({"float_enabled": show})
        if show:
            if self.float_win is None:
                self._create_float()
            else:
                try:
                    self.float_win.show()
                except Exception:
                    pass
            self._float_shown = True
        else:
            self._float_shown = False
            if self.float_win is not None:
                try:
                    self.float_win.hide()
                except Exception:
                    pass

    def open_main(self):
        try:
            self.main_win.show()
            self.main_win.restore()
            self.maximized = False
            fix_taskbar_minimize(self.main_win)
        except Exception:
            pass
        try:
            h = _hwnd(self.main_win)
            ctypes.windll.user32.SetForegroundWindow(h)
        except Exception:
            pass

    def quit(self):
        try:
            if self.float_win is not None:
                self.float_win.destroy()
        except Exception:
            pass
        try:
            if self.main_win is not None:
                self.main_win.destroy()
        except Exception:
            pass

    def run(self):
        set_app_user_model_id()
        settings = self.db.get_settings()
        self.main_win = webview.create_window(
            "番茄树 · PomoTree", url=self.base,
            width=1280, height=820, min_size=(MIN_W, MIN_H),
            frameless=True, easy_drag=False, resizable=True,
            background_color={"light": "#f1efe8", "moss": "#0b0d10", "dark": "#120e09"}.get(settings.get("theme"), "#120e09"),
            shadow=True, js_api=self.api,
        )
        self._float_shown = False
        if settings.get("float_enabled", True):
            self._create_float()
        try:
            self.main_win.events.loaded += lambda: (round_corners(self.main_win, 2),
                                                    apply_window_icon(self.main_win),
                                                    fix_taskbar_minimize(self.main_win))
            self.main_win.events.closed += lambda: self.quit()
        except Exception:
            pass

        def after_start():
            time.sleep(0.5)
            round_corners(self.main_win, 2)
            apply_window_icon(self.main_win)
            fix_taskbar_minimize(self.main_win)
            if self.float_win is not None:
                round_corners(self.float_win, 2)
                apply_window_icon(self.float_win)
            try:
                self.open_main()          # keep keyboard focus on the main window at launch
            except Exception:
                pass
            # guard against a rare startup race where the main window ends up minimized
            def _ensure_main_visible():
                for _ in range(2):
                    try:
                        h = _hwnd(self.main_win)
                        if h and ctypes.windll.user32.IsIconic(ctypes.c_void_p(h)):
                            ctypes.windll.user32.ShowWindow(ctypes.c_void_p(h), 9)   # SW_RESTORE
                    except Exception:
                        pass
                    time.sleep(0.8)
            threading.Thread(target=_ensure_main_visible, daemon=True).start()
            if settings.get("hotkey_enabled", True):
                HotkeyThread(self.engine).start()

        set_app_user_model_id()
        webview.start(after_start, gui="edgechromium", private_mode=False,
                      storage_path=os.path.join(pt_core.DATA_DIR, "webview"),
                      debug=os.environ.get("POMOTREE_DEBUG") == "1")


class FloatApi:
    """JS bridge for the float window."""

    def __init__(self, app: PomoApp):
        self._app = app

    def open_main(self):
        self._app.open_main()
        return {"ok": True}

    def float_hide(self):
        self._app.set_float_visible(False, persist=True)
        return {"ok": True}

    def get_bounds(self):
        return get_window_bounds(self._app.float_win, (0, 0, FLOAT_W, FLOAT_H))

    def set_bounds(self, x, y, width, height):
        return set_window_bounds(self._app.float_win, x, y, width, height)


MIN_W, MIN_H = 1020, 680


def main(argv=None):
    ap = argparse.ArgumentParser(description="PomoTree desktop app")
    ap.add_argument("--data", default=None, help="data directory")
    ap.add_argument("--demo", action="store_true", help="seed demo data if empty")
    ap.add_argument("--browser", action="store_true", help="run the local server only (open in a browser)")
    ap.add_argument("--port", type=int, default=0)
    args = ap.parse_args(argv)

    if args.data:
        pt_core.DATA_DIR = args.data
        pt_core.DB_PATH = os.path.join(args.data, "pomotree.db")

    if not args.browser and not acquire_single_instance():
        focus_existing_window()
        print("番茄树已经在运行，已切换到现有窗口。")
        return

    db = DB(pt_core.DB_PATH)
    if args.demo and not db.q("SELECT 1 FROM sessions LIMIT 1"):
        pt_core.seed_demo(db)
    engine = TimerEngine(db, sampler=pt_focus.ForegroundSampler())
    srv = APIServer(db, engine, port=args.port)
    srv.start()

    if args.browser:
        print(f"http://127.0.0.1:{srv.port}/", flush=True)
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            return

    app = PomoApp(db, engine, srv.port)
    app.run()


if __name__ == "__main__":
    try:
        main()
    except Exception:
        os.makedirs(pt_core.DATA_DIR, exist_ok=True)
        with open(os.path.join(pt_core.DATA_DIR, "error.log"), "a", encoding="utf-8") as f:
            f.write(f"\n==== {time.strftime('%Y-%m-%d %H:%M:%S')} ====\n")
            f.write(traceback.format_exc())
        raise
