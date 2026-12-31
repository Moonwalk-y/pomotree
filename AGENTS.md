# AGENTS.md — 给 AI 助手的 PomoTree 操作手册

本文件写给 AI 助手（Hermes、Claude Code 或任何能执行命令、发 HTTP 请求的 agent）。
用户把这个仓库交给你，说「帮我装好 / 跑起来 / 管理我的番茄钟和任务」时，照本文档做。
人类用户请看 README.md。

## 这是什么

PomoTree（番茄树）是一个**纯本地**的学习番茄钟桌面应用（Windows）：
番茄计时 + 置顶悬浮窗 + 学习记录/统计 + 目标/任务管理 + 学习笔记长出的知识树 + 可选的 AI 详细笔记与 Obsidian 导出。

架构对你很友好：

- 所有数据在本机 SQLite（默认 `data/pomotree.db`），无云服务、无账号。
- 所有功能都通过 `127.0.0.1` 上的 HTTP JSON API 暴露（`pt_server.py`）。
  **你不需要操作 GUI，直接调 API 就能完全控制它**：计时、学科、任务、目标、记录、统计、设置。
- 桌面壳（`app.py`，pywebview/WebView2）内嵌同一个 API 服务，GUI 和你看到的是同一份状态。

## 安装（Windows）

要求：Windows 10/11（WebView2 Runtime，Win11 自带）、Python 3.10+。

```bat
cd pomotree
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

注意：

- 若你的运行环境注入了 `PYTHONPATH`（某些 agent 运行时会），装包/验证一律加 `env -u PYTHONPATH`（git-bash）或先清空该环境变量，否则 pip 会误判依赖已满足。
- 依赖很轻：pywebview + pythonnet 相关（见 requirements.txt）。纯 API 模式（pt_server.py）只用标准库 + pt_core，不依赖 pywebview。

## 运行模式（三选一）

```bat
:: 1) 桌面应用（给用户用的 GUI；单实例互斥，重复启动会聚焦已有窗口）
.venv\Scripts\python.exe app.py
::    或双击 pomotree.bat（pythonw，无控制台）

:: 2) 只起服务，用浏览器打开（无桌面壳）
.venv\Scripts\python.exe app.py --browser --port 8765

:: 3) 无头 API 服务（最适合 agent 控制与测试）
.venv\Scripts\python.exe pt_server.py --port 8765
```

通用参数：`--data <目录>` 换数据目录（默认 `data/`，也可用环境变量 `POMOTREE_DATA`）；
`--demo` 空库时播种演示数据（5 学科/25 天/56 条记录）。
**做实验/测试时务必用独立的 `--data` 临时目录，不要碰用户真实数据。**

## 找到正在运行的实例

服务启动时会把连接信息写到 **`<数据目录>/server.json`**：

```json
{"app": "pomotree", "port": 54321, "pid": 12345, "base": "http://127.0.0.1:54321", "started_at": 1767100000.0, "db": "...\\data\\pomotree.db"}
```

桌面版默认绑定随机端口且可能无控制台（pythonw），这个文件是你发现它的唯一可靠途径。
读取后**必须验证**：`GET <base>/api/ping` 返回 `{"ok": true, "app": "pomotree", ...}` 才算活着
（进程崩溃后文件会残留；必要时核对 pid 是否存活）。

## API 参考

Base：`http://127.0.0.1:<port>/api`。请求/响应均为 JSON（UTF-8）。无鉴权，但只绑 127.0.0.1——
**不要把它代理/转发到外网**。错误返回 `{"error": "..."}`（400/500）。
查询参数里的中文（如 `topic=`）要 URL 编码（requests/curl --data-urlencode 会自动处理）。

### 状态与计时（核心）

| 端点 | 说明 |
|---|---|
| `GET /ping` | 存活检查 |
| `GET /state?ev=N` | 全量状态：`timer`、`today`（今日秒数/番茄数/目标）、`settings`、`pending_summary`（待生成笔记的完成卡）、`notes_job`、`events`（ev 之后的事件）|
| `POST /timer/start` | 开始/继续（idle→running）|
| `POST /timer/pause` | 暂停 |
| `POST /timer/toggle` | 按当前状态自动 start/pause |
| `POST /timer/skip` | 结束当前阶段，切到下一阶段（专注→休息；**不自动开始**，除非设置 auto_start）|
| `POST /timer/abandon` | 放弃当前阶段（专注会按部分时长补记一条 partial 记录）|
| `POST /timer/reset` | 复位到专注 idle |
| `POST /timer/context` | 设置本轮上下文 `{"subject_id": 1, "task_id": 2, "note": "本次学习内容"}`（都可省；给 task_id 会自动带出学科）|

所有 timer 命令返回 `{"timer": {...}}`。`timer` 字段：
`mode`(focus/short/long)、`status`(idle/running/paused)、`duration`/`remaining`/`elapsed`（秒）、
`end_at`、`cycle`、`ctx`、`ev_id`、`monitoring`（专注度监控是否正在采样）。

计时语义：专注自然走完会**自动记录一条 session**（带 ctx 的学科/任务/学习内容），
并按设置自动进入休息；应用重启时会把到期未结算的番茄补记上。状态以引擎为准，别自己缓存推算。

### 记录 / 学科 / 任务 / 目标

| 端点 | 说明 |
|---|---|
| `GET /sessions?date=YYYY-MM-DD&limit=&offset=` | 列记录 |
| `POST /sessions` | 补录：`{"minutes": 25, "subject_id": 1, "note": "学了什么", "status": "completed"}`；minutes 1–600；status 缺省 `manual`（不算完成番茄，要计入统计用 `completed`）|
| `PATCH /sessions/<id>` / `DELETE /sessions/<id>` | 改/删记录 |
| `POST /sessions/<id>/notes` | 用 AI 把该记录的学习内容生成详细笔记（同步，可能 10–60s，需配 Key）|
| `POST /sessions/<id>/notes/dismiss` | 隐藏完成卡，不生成 |
| `GET/POST /subjects`，`PATCH/DELETE /subjects/<id>` | 学科 CRUD：`{"name": "软件工程", "color": "#ff6a4d"}`；删除有记录的学科需 `?force=1`（记录回落到默认学科）|
| `GET/POST /tasks`，`PATCH/DELETE /tasks/<id>` | 任务 CRUD：`{"title": "...", "subject_id": 1, "goal_id": 2, "est_pomos": 3, "due_date": "YYYY-MM-DD", "note": "..."}`；完成：`PATCH {"status": "done"}`（重开 `"open"`）|
| `GET/POST /goals`，`PATCH/DELETE /goals/<id>` | 目标 CRUD：`{"title": "...", "note": "...", "deadline": "YYYY-MM-DD"}`；完成 `PATCH {"done": true}` |
| `GET /stats` | 统计：热力图、按学科/按天汇总、知识树计数等 |
| `GET /export` | 全量数据导出（JSON）|

### 知识树 / 笔记

| 端点 | 说明 |
|---|---|
| `GET /knowledge` | 整棵树：root→学科→主题（每主题一篇笔记）|
| `GET /knowledge/note?subject_id=&topic=` | 读某篇笔记全文 |
| `POST /knowledge/note` | 手动写/改笔记 `{"subject_id": 1, "topic": "RUP", "content": "markdown"}` |
| `DELETE /knowledge/note/<id>` | 删笔记 |
| `POST /ai/notes` | 批量生成：`{"scope": "today"/"week"/"all"/"session", "session_id": N}`（一次最多 5 条，需配 Key）|

### 专注度监控（M1，实验，默认关闭）

| 端点 | 说明 |
|---|---|
| `GET /focus/report?session_id=N` | 取某条专注记录的本地专注度报告 `{"report": {...}}`；无报告返回 `{"report": null}` |

- 开关 `focus_monitor`(false)、采样间隔 `focus_poll_sec`(5，钳制 2–60)。开启后**仅在专注阶段运行中**按间隔读前台窗口的进程名+标题，分类为 学习/离题/聊天(隐私)/其他，番茄结束结算成报告存本地 `focus_reports` 表。
- `state.timer.monitoring` 反映当前是否正在采样（开监控 + 有采样器 + focus running 才为 true），前端据此显示「监控中」指示器。
- 报告字段：`score`(0–100)、`on_task_pct`、`drift_count`、`tracked_sec`、`duration_sec`、`categories{study,drift,privacy,other}`、`apps[]`(Top12)、`drifts[]`(离题片段)、`suggestions[]`。完成卡 `pending_summary` 附带 `focus_score/focus_on_task_pct/focus_drift_count`。
- **隐私底线**：不截屏、不上云、不调模型；微信/QQ 等隐私窗口只计为「离开」，**其标题不落库**（报告只保留「离题」窗口标题用于展示被什么带跑）；报告纯本地，删除记录会级联删报告。

### 设置与集成

- `GET /settings`、`POST /settings`（部分键即可）。常用键：
  `focus_min`(25) `short_min`(5) `long_min`(15) `long_every`(4)
  `auto_start_break`(true) `auto_start_focus`(false) `daily_goal_min`(120)
  `sound` `sound_style`(harp/wood/wind) `notify` `theme`(dark/light/moss) `float_enabled`
  `obsidian_vault` `obsidian_folder` `obsidian_auto` `keyword_ai`
  `ai_base` `ai_model` `ai_key_env` `ai_thinking`
  `focus_monitor`(false) `focus_poll_sec`(5) —— 专注度监控（M1，实验），见上「专注度监控」节
- AI 笔记（可选）：OpenAI 兼容接口。Key 从环境变量读（键名由 `ai_key_env` 指定，默认 `DEEPSEEK_API_KEY`；
  也支持 `%LOCALAPPDATA%\hermes\.env` / `~/.hermes/.env`）。不配 Key 时番茄钟/记录/统计/手动笔记/阅读类存档照常可用。
- Obsidian（可选）：`GET /obsidian/status`、`POST /obsidian/export`（全量重写 vault 里本应用自己的三个子目录）、
  `POST /obsidian/open {"path": "知识点/软件工程/RUP.md"}`。

## 典型工作流

**帮用户开始一个番茄：**
```
GET /subjects                     → 选学科（没有就 POST 建一个）
POST /timer/context {"subject_id": S, "note": "本轮要学的内容"}
POST /timer/start
```

**替用户补录刚才的学习：**
`POST /sessions {"minutes": 40, "subject_id": S, "note": "...", "status": "completed"}`

**管理任务：** `GET /tasks` 看待办 → `POST /tasks` 派任务 → 完成后 `PATCH /tasks/<id> {"status":"done"}`。

**日报/周报：** `GET /stats` + `GET /sessions?date=...`，自己汇总成自然语言报告。

**督学循环（可选）：** 定时 `GET /state`，发现 idle 且有待办任务时提醒用户开始；
发现 `pending_summary` 时提醒写学习内容/生成笔记。提醒走你自己的消息渠道，应用本身不发消息。

## 安全规则（必须遵守）

1. **删除类操作先征得用户同意**：DELETE sessions/subjects(?force=1)/knowledge note、Obsidian 导出会重写 vault 文件。
2. **实验用临时数据目录**（`--data <scratch目录>`），不往用户真实 `data/pomotree.db` 写测试数据；
   临时库里把 `obsidian_auto`、`keyword_ai` 关掉，避免误写用户 vault / 误调 AI。
3. **应用运行时不要直接改 SQLite**，一律走 API（引擎有内存状态，直接改库会被覆盖或产生不一致）。
4. **不代用户做 AI 消费决策**：批量生成笔记、改 `ai_base/ai_model/ai_key_env` 前先确认；Key 是敏感信息，永不复述/外发。
5. **悬浮窗是用户自己开关的**（`float_enabled`），不要擅自打开或关闭。
6. 服务只绑 127.0.0.1，不做端口转发/内网穿透。
7. 桌面版单实例互斥：重复启动 `app.py` 只会聚焦已有窗口，不是 bug。
8. **专注度监控（M1）默认关闭**：开启前确认用户知情。它只读前台窗口进程名/标题，**不截屏、不上云、不调模型**；隐私窗口（微信/QQ 等）标题不落库。报告纯本地，不要外发或同步到云端。

## 验证清单（装完/改完必跑）

```bat
.venv\Scripts\python.exe -c "import pt_core, pt_server; print('IMPORT_OK')"
.venv\Scripts\python.exe -m unittest discover -s tests -v
```

再在**临时数据目录**起 `pt_server.py --port <空闲端口> --data <临时目录>`，走一遍：
ping → 建学科 → timer/context → start → pause → toggle → skip → reset →
补录一条 completed session → tasks/goals CRUD → GET stats → GET export。
完事关掉临时服务。桌面版另需确认主窗/悬浮窗正常渲染（GUI 层面）。
