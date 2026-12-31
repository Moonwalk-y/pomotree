# 番茄树 PomoTree

一个给自己用的学习番茄钟桌面应用：番茄计时 + 置顶悬浮窗 + 学习记录/统计/目标/任务 + 由学习笔记长出的知识树（思维导图）+ Obsidian 联动 + AI 详细笔记。

纯本地运行，数据全部存本机 SQLite，不依赖任何云服务。界面无框架，纯 HTML/CSS/JS，桌面壳用 [pywebview](https://pywebview.flowrl.com/)（Windows / WebView2）。

## 功能

- **番茄钟**：专注 / 短休 / 长休可调，自动开始下一阶段，提示音 + 通知，结束时把到期未结算的番茄补记上。
- **置顶悬浮窗**：360×88 的小药丸，随时看剩余时间/当前学科，可展开随手记，`Ctrl+Alt+P` 全局热键。
- **学习记录**：每次番茄可以写「本次学习内容」；支持补录。统计页有热力图、按学科/按天汇总、目标与任务管理。
- **知识树**：笔记自动（或手动）生成主题笔记，按学科 → 主题展示；点节点或右侧清单看全文，可编辑/删除/重新生成。
  - 普通学科：可选调用 OpenAI 兼容的 LLM（默认 DeepSeek）把学习内容拆成多个主题，每个主题生成一篇详细笔记（定义 / 核心内容 / 易混与易错 / 书中原文 / 我的问题）。
  - 阅读 / 读书类学科：不调用 AI，原笔记原样存档成一棵新节点。
- **Obsidian 联动**：把知识树导出为 Markdown（`知识点/<学科>/<主题>.md`、`学科/<学科>.md`、`日志/YYYY-MM-DD.md`、索引 MOC），支持一键在 Obsidian 打开。
- **三套外观**：深夜（dark，深夜书房·暖台灯琥珀）/ 白天（light，印刷海报·瑞士网格）/ 流浪地球·MOSS（moss，石墨任务控制台 + 信号红）。

## 交给你的 AI 助手

这个应用从设计上就是「agent 可控」的：所有功能都走本地 HTTP API，任何 AI 助手（Hermes、Claude Code 等）
都能不碰 GUI 直接控制番茄钟、任务、记录和统计。

把仓库交给你的助手，说一句「读 AGENTS.md，帮我装好并跑起来」即可：

- **[AGENTS.md](AGENTS.md)** 是写给助手看的完整操作手册：安装、运行、API 参考、典型工作流、安全规则。
- 应用启动时会把端口写进 `data/server.json`，助手据此找到正在运行的实例，通过 `/api/*` 接管
  （开始番茄、派任务、补录、出日报都行）。
- 助手督学、定时提醒这类玩法见 AGENTS.md 的「典型工作流」。

## 环境要求

- Windows 10/11（WebView2 Runtime；Win11 自带）
- Python 3.10+（开发用 3.13）

## 运行

```bat
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe app.py
```

也可以直接双击 `pomotree.bat`（无控制台窗口）。

常用参数：

```bat
.venv\Scripts\python.exe app.py --data .demo --demo   :: 用单独的演示数据库并播种示例数据
.venv\Scripts\python.exe app.py --browser            :: 只起本地服务，用浏览器打开
.venv\Scripts\python.exe pt_server.py --port 8765 --data .demo --demo   :: 独立起一个 API + 前端服务
```

数据默认在 `data/pomotree.db`（可用 `--data <目录>` 或环境变量 `POMOTREE_DATA` 改）。

## AI 笔记（可选）

普通学科生成详细笔记需要一个 OpenAI 兼容接口的 Key，默认走 DeepSeek：

- 环境变量 `DEEPSEEK_API_KEY`（也支持放在 `%LOCALAPPDATA%\hermes\.env` 或 `~/.hermes/.env` 里）
- 接口地址 / 模型 / Key 的环境变量名可在应用「设置」里改（默认 `https://api.deepseek.com`、`deepseek-chat`）

不配 Key 也能用：番茄钟、记录、统计、知识树手动编辑、阅读类原笔记存档、Obsidian 导出都不依赖 AI。

## 目录结构

```
AGENTS.md          给 AI 助手的操作手册（安装/运行/API/工作流/安全规则）
app.py             桌面入口：主窗 + 悬浮窗 + 单实例互斥 + 全局热键
pt_server.py       本地 HTTP 服务（127.0.0.1）：静态前端 + /api/*
pt_core.py         SQLite schema/迁移、TimerEngine、笔记生成、Obsidian 导出、统计
web/
  index.html       主窗页面（专注 / 统计 / 任务 / 知识树）
  float.html       悬浮窗页面
  css/ js/         样式与前端逻辑（无框架）
assets/            应用图标、提示音
tools/             图标与提示音生成脚本
```

## 数据与隐私

- `data/`（`pomotree.db`、自动备份、WebView2 运行目录）已加入 `.gitignore`，不会进仓库。
- 除你主动配置的 AI 接口外，应用不外发任何数据。
