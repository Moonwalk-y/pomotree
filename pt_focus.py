"""番茄树 · 专注度监控（M1：前台窗口追踪，不截屏、不上云）。

设计要点：
- 只在「专注模式 + 运行中 + 用户开了 focus_monitor」时采样前台窗口。
- 采样器可注入（ForegroundSampler 是 Win32 实现；测试用假采样器），
  所以 pt_core 的计时引擎保持 UI/OS 无关、可单测。
- classify / build_report 是纯函数，便于单测。
- 报告纯本地：只存聚合结果（focus_reports 表），不存截图、不出本机。
"""
import os
import sys
import time

POLL_DEFAULT = 5

# ---------------- 前台窗口采样（Windows / Win32） ----------------

class ForegroundSampler:
    """读取当前前台窗口的 进程名 / 标题 / pid。仅 Windows 有效；
    其它平台或调用失败返回 None（监控自动跳过该次采样）。"""

    def __init__(self):
        self.ok = sys.platform == "win32"
        if self.ok:
            import ctypes
            from ctypes import wintypes
            self._ct = ctypes
            self._u = ctypes.windll.user32
            self._k = ctypes.windll.kernel32
            self._wintypes = wintypes
            self._u.GetForegroundWindow.restype = wintypes.HWND
            self._u.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
            self._u.GetWindowTextLengthW.argtypes = [wintypes.HWND]
            self._u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
            self._u.GetWindowThreadProcessId.restype = wintypes.DWORD
            self._k.OpenProcess.restype = wintypes.HANDLE
            self._k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            self._k.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
            self._k.CloseHandle.argtypes = [wintypes.HANDLE]

    def __call__(self):
        if not self.ok:
            return None
        try:
            ct, u, k, wt = self._ct, self._u, self._k, self._wintypes
            hwnd = u.GetForegroundWindow()
            if not hwnd:
                return None
            n = u.GetWindowTextLengthW(hwnd)
            buf = ct.create_unicode_buffer(n + 1)
            u.GetWindowTextW(hwnd, buf, n + 1)
            title = buf.value
            pid = wt.DWORD()
            u.GetWindowThreadProcessId(hwnd, ct.byref(pid))
            app = ""
            # PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            h = k.OpenProcess(0x1000, False, pid.value)
            if h:
                try:
                    size = wt.DWORD(1024)
                    pbuf = ct.create_unicode_buffer(1024)
                    if k.QueryFullProcessImageNameW(h, 0, pbuf, ct.byref(size)):
                        app = os.path.basename(pbuf.value)
                finally:
                    k.CloseHandle(h)
            return {"app": app, "title": title, "pid": int(pid.value)}
        except Exception:
            return None


# ---------------- 分类（纯函数） ----------------

# 隐私应用：前台是这些时只记时长、不截屏（M2 用），报告里单列
_PRIVACY_APPS = {
    "qq.exe", "qqprotect.exe", "tim.exe", "wechat.exe", "weixin.exe", "wechatapp.exe",
    "telegram.exe", "dingtalk.exe", "feishu.exe", "lark.exe", "foxmail.exe", "outlook.exe",
    "thunderbird.exe", "mailmaster.exe", "1password.exe", "keepass.exe", "keepassxc.exe",
    "bitwarden.exe", "lastpass.exe", "enpass.exe", "slack.exe", "discord.exe",
}
_PRIVACY_TITLE = ("微信", "wechat", "qq", "邮箱", "邮件", "mail", "telegram", "私信", "聊天")

# 漂移（娱乐/社交/购物/游戏）关键词：命中浏览器标题或进程名
_DRIFT_TITLE = (
    "bilibili", "哔哩哔哩", "b站", "youtube", "抖音", "douyin", "tiktok", "微博", "weibo",
    "知乎", "zhihu", "贴吧", "tieba", "小红书", "xiaohongshu", "twitter", "x.com", "facebook",
    "instagram", "netflix", "爱奇艺", "iqiyi", "腾讯视频", "v.qq.com", "优酷", "youku",
    "斗鱼", "douyu", "虎牙", "huya", "twitch", "steam", "淘宝", "taobao", "京东", "jd.com",
    "天猫", "tmall", "拼多多", "游戏", "原神", "genshin", "王者荣耀", "lol", "英雄联盟",
    "崩坏", "star rail", "明日方舟", "arknights", "cs2", "csgo", "valorant", "apex",
)
_DRIFT_APPS = {
    "bilibili.exe", "iqiyi.exe", "qqlive.exe", "youku.exe", "douyu.exe", "huya.exe",
    "steam.exe", "steamwebhelper.exe", "epicgameslauncher.exe", "battle.net.exe", "wow.exe",
    "genshinimpact.exe", "starrail.exe", "arknights.exe", "valorant.exe", "csgo.exe", "cs2.exe",
    "leagueclient.exe", "league of legends.exe", "potplayer.exe", "vlc.exe", "kmplayer.exe",
}

# 学习类应用：PDF / 代码 / 办公 / 笔记 / 终端
_STUDY_APPS = {
    "acrord32.exe", "acrobat.exe", "sumatrapdf.exe", "foxitreader.exe", "foxitpdfreader.exe",
    "pdfeditor.exe", "wps.exe", "et.exe", "wpp.exe", "winword.exe", "excel.exe", "powerpnt.exe",
    "code.exe", "code - insiders.exe", "devenv.exe", "pycharm64.exe", "idea64.exe", "webstorm64.exe",
    "goland64.exe", "clion64.exe", "rider64.exe", "sublime_text.exe", "notepad++.exe", "cursor.exe",
    "obsidian.exe", "notion.exe", "typora.exe", "logseq.exe", "siyuan.exe", "wolai.exe",
    "windowsterminal.exe", "cmd.exe", "powershell.exe", "pwsh.exe", "bash.exe", "mintty.exe",
    "python.exe", "pythonw.exe", "jupyter.exe", "matlab.exe", "zotero.exe", "endnote.exe",
    "anki.exe", "eudic.exe", "goldendict.exe", "calibre.exe", "kindle.exe", "bookxnote.exe",
}
_BROWSER_APPS = {"chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe", "360se.exe",
                 "360chrome.exe", "qqbrowser.exe", "sogouexplorer.exe", "maxthon.exe", "vivaldi.exe",
                 "iexplore.exe", "chromium.exe", "arc.exe"}

# 番茄树自身 / 系统桌面：既不算学习也不算漂移
_SELF_TITLE = ("番茄树", "pomotree")
_OTHER_APPS = {"explorer.exe", "dwm.exe", "searchhost.exe", "shellexperiencehost.exe",
               "applicationframehost.exe", "systemsettings.exe", "taskmgr.exe"}


def classify(app, title, ctx=None):
    """把一次前台采样归类：study / drift / privacy / other。纯函数。"""
    a = (app or "").lower().strip()
    t = (title or "").lower()
    # 番茄树自身优先（pythonw.exe 跑着 app.py，标题含番茄树）
    if any(k in t for k in _SELF_TITLE):
        return "other"
    if a in _PRIVACY_APPS or any(k in t for k in _PRIVACY_TITLE):
        return "privacy"
    if a in _DRIFT_APPS or any(k in t for k in _DRIFT_TITLE):
        return "drift"
    if a in _BROWSER_APPS:
        # 浏览器默认算学习，但标题命中漂移/隐私关键词时改判（上面已先判漂移/隐私）
        return "study"
    if a in _STUDY_APPS:
        return "study"
    if a in _OTHER_APPS or not a:
        return "other"
    return "other"


# ---------------- 报告聚合（纯函数） ----------------

def _fmt_ts(ts):
    try:
        return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(float(ts)))
    except (TypeError, ValueError):
        return ""


def build_report(samples, duration_sec, ctx=None, started=None, ended=None, poll_sec=POLL_DEFAULT):
    """samples: [(ts, app, title, category), ...] 按时间升序。
    每个采样近似代表 poll_sec 秒。返回可直接 JSON 序列化的报告 dict。"""
    ctx = ctx or {}
    poll_sec = max(1, int(poll_sec or POLL_DEFAULT))
    n = len(samples)
    # 每个样本权重 = 采样时记录的间隔（5 元组第 5 位）；旧式 4 元组回退 poll_sec。
    # 中途修改 focus_poll_sec 不会把历史样本按新间隔重加权（修 tracked 超 duration 的失真）。
    weights = [float(s[4]) if len(s) > 4 else float(poll_sec) for s in samples]
    tracked = sum(weights)
    cat_sec = {"study": 0, "drift": 0, "privacy": 0, "other": 0}
    apps = {}
    for i, s in enumerate(samples):
        ts, app, title, cat = s[0], s[1], s[2], s[3]
        w = weights[i]
        cat = cat if cat in cat_sec else "other"
        cat_sec[cat] += w
        key = app or "(未知)"
        rec = apps.setdefault(key, {"app": key, "sec": 0, "category": cat, "title_sample": ""})
        rec["sec"] += w
        # 隐私合规：只保留「离题」窗口标题（展示被什么带跑）；隐私/学习/其他/未知一律不存标题，
        # 避免 QQ 联系人名、邮件主题等敏感内容落库（兑现「隐私窗口不记录内容」承诺）。
        if cat == "drift" and len(title or "") > len(rec["title_sample"]):
            rec["title_sample"] = title or ""
        # 若同一进程出现过漂移，整体标漂移（便于报告醒目）
        if cat == "drift":
            rec["category"] = "drift"
        elif cat == "privacy" and rec["category"] != "drift":
            rec["category"] = "privacy"

    study_sec = cat_sec["study"]
    on_task_pct = round(100.0 * study_sec / tracked, 1) if tracked else 0.0

    # 漂移事件：连续 drift 采样合并成一段；应用切换或时间间隙过大（锁屏/采样失败）则断开，
    # 避免把相隔十分钟的两段合并成「sec 很小却跨十分钟」的自相矛盾片段。
    drifts = []
    run = None
    prev_ts = None
    gap_limit = 2 * poll_sec
    for i, s in enumerate(samples):
        ts, app, title, cat = s[0], s[1], s[2], s[3]
        if cat == "drift":
            gap = (ts - prev_ts) if prev_ts is not None else 0
            if run and run["app"] == (app or "(未知)") and gap <= gap_limit:
                run["end"] = ts
                run["sec"] += weights[i]
                if len(title or "") > len(run["title_sample"]):
                    run["title_sample"] = title or ""
            else:
                if run:
                    drifts.append(run)
                run = {"app": app or "(未知)", "start": ts, "end": ts, "sec": weights[i],
                       "title_sample": title or ""}
        else:
            if run:
                drifts.append(run)
                run = None
        prev_ts = ts
    if run:
        drifts.append(run)
    for d in drifts:
        d["start_at"] = _fmt_ts(d["start"])
        d["end_at"] = _fmt_ts(d["end"])
        d.pop("start", None)
        d.pop("end", None)
    drifts.sort(key=lambda x: -x["sec"])

    drift_sec = cat_sec["drift"]
    drift_ratio = (drift_sec / tracked) if tracked else 0.0
    score = int(round(on_task_pct))
    score -= min(20, 4 * len(drifts))          # 每次漂移扣分，封顶 20
    score -= int(round(drift_ratio * 15))      # 漂移时长占比再扣一点
    score = max(0, min(100, score))

    suggestions = _suggestions(on_task_pct, drifts, cat_sec, tracked, duration_sec, poll_sec)

    apps_list = sorted(apps.values(), key=lambda x: -x["sec"])
    return {
        "duration_sec": int(duration_sec or 0),
        "tracked_sec": tracked,
        "sample_count": n,
        "poll_sec": poll_sec,
        "on_task_pct": on_task_pct,
        "score": score,
        "categories": cat_sec,
        "apps": apps_list,
        "drifts": drifts,
        "drift_count": len(drifts),
        "suggestions": suggestions,
        "started_at": _fmt_ts(started),
        "ended_at": _fmt_ts(ended),
        "subject_name": ctx.get("subject_name") or "",
        "task_title": ctx.get("task_title") or "",
    }


def _suggestions(on_task_pct, drifts, cat_sec, tracked, duration_sec, poll_sec):
    out = []
    if not tracked:
        return ["这次没有采到前台窗口记录（可能没开监控、中途暂停或重启过），无法评估专注度。"]
    if duration_sec and tracked < duration_sec * 0.5:
        out.append("记录覆盖不足一半（中途暂停/重启过），结果仅供参考。")
    if drifts:
        top = drifts[0]
        mm = max(1, round(top["sec"] / 60))
        out.append(f"最大的一次分心是「{top['app']}」约 {mm} 分钟；下次开始前把它关掉或全屏专注，能省不少。")
        if len(drifts) >= 3:
            out.append(f"这次一共漂移 {len(drifts)} 次，碎片化比较严重；试试把番茄缩短到 15 分钟，先稳住节奏。")
    priv = cat_sec.get("privacy", 0)
    if priv >= poll_sec * 3:
        out.append(f"回消息/处理私事占了约 {max(1, round(priv / 60))} 分钟，可以攒到休息时统一回。")
    if on_task_pct >= 85 and not drifts:
        out.append("几乎全程都在学习内容上，非常稳，保持这个节奏。")
    elif on_task_pct < 50:
        out.append("超过一半时间没在学习上；先别急着加长番茄，把干扰源清掉更重要。")
    if not out:
        out.append("整体不错，注意保持。")
    return out


# ---------------- 收集器（由计时引擎驱动） ----------------

class FocusMonitor:
    """被动收集器：引擎在运行中按 poll_sec 调 tick()，结束时调 finalize()。
    不自己起线程，生命周期完全跟随计时引擎，避免多余的线程/竞态。"""

    def __init__(self, sampler=None):
        self.sampler = sampler
        self._samples = []
        self._last = 0.0
        self._phase_started = None
        self.active = False

    def begin(self, phase_started, ctx):
        self._samples = []
        self._phase_started = phase_started
        self._last = 0.0
        self.active = True

    def resume(self, phase_started, ctx):
        self._phase_started = phase_started
        self.active = True

    def start_phase(self, phase_started, ctx):
        """新阶段则清空重采；同一阶段续跑（暂停后恢复）则保留已采样本。"""
        if self._phase_started != phase_started:
            self.begin(phase_started, ctx)
        else:
            self.resume(phase_started, ctx)

    def pause(self):
        self.active = False

    def discard(self):
        self.active = False
        self._samples = []
        self._phase_started = None

    def tick(self, now, poll_sec, ctx):
        if not self.active or self.sampler is None:
            return
        poll_sec = max(1, int(poll_sec or POLL_DEFAULT))
        if now - self._last < poll_sec:
            return
        self._last = now
        s = self.sampler()
        if not s:
            return
        cat = classify(s.get("app"), s.get("title"), ctx)
        self._samples.append((now, s.get("app", ""), s.get("title", ""), cat, poll_sec))

    def finalize(self, duration_sec, ctx, started, ended, poll_sec=POLL_DEFAULT):
        """结算并清空样本，返回报告 dict（无样本则 None）。落库由引擎负责，本模块不依赖 DB。"""
        self.active = False
        samples = self._samples
        self._samples = []
        self._phase_started = None
        if not samples:
            return None
        return build_report(samples, duration_sec, ctx, started, ended, poll_sec)

    @property
    def sample_count(self):
        return len(self._samples)
