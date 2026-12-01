# Kindle AI News

Kindle AI News 把 RSS、Atom 和 Hacker News 的标题整理成中文资讯看板。Windows PC 或 Linux 主机负责采集、AI 分类、去重、排版和 HTTP 服务。Kindle Paperwhite 4（KPW4）从局域网取一张 1072×1448 的 8 位灰度 PNG，再交给 FBInk 显示。显示流程适用于触控失灵、已配置自动 Wi-Fi 的越狱 KPW4。

*Kindle AI News is a headline-based news dashboard that serves a grayscale PNG to a Kindle over the local network.*

## 快速开始

需要 Python 3.12 或更新版本、中文字体、可访问新闻源的网络，以及用于实际推理的 DeepSeek API Key。本次离线验证使用 Windows 和 Python 3.13。Ubuntu 24.04 的准备步骤见[部署指南](docs/deployment.md)。

### Windows PowerShell

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
Copy-Item user_profile.example.json user_profile.json
notepad .env
.\.venv\Scripts\python.exe -B -X utf8 -m unittest discover -s tests -v
```

### Windows CMD

```bat
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
copy .env.example .env
copy user_profile.example.json user_profile.json
notepad .env
.venv\Scripts\python.exe -B -X utf8 -m unittest discover -s tests -v
```

只在首次安装时执行复制命令。在项目根目录的 `.env` 填入 `DEEPSEEK_API_KEY=你的密钥`，`user_profile.json` 可从通用示例开始。当前发布版从项目 `.env` 读取密钥，旧终端继承的同名环境变量不参与取值。分类请求会发送标题、来源、时间和画像 JSON，请用可发送给服务提供方的编辑偏好。

以下使用 `python` 代表项目虚拟环境中的解释器。首次上线先按[操作手册](docs/operations.md)做逐步验收，或直接启动统一入口。启动会立即联网采集，缓存缺失时还会发起计费推理。

```console
python -X utf8 -u main.py
```

在主机浏览器打开 `http://127.0.0.1:8765/dashboard.png`。首次成功发布且完成渲染后，使用 `http://主机局域网IP:8765/dashboard.png` 配置 Kindle。按 `Ctrl+C` 停止，等待调度线程退出。HTTP 监听 `0.0.0.0:8765`，请仅在可信局域网使用。

## 数据流

```mermaid
flowchart LR
    A["RSS / Atom / Hacker News"] --> B["采集与 SQLite"]
    B --> C["24 小时快照与精确去重"]
    C --> D["分类缓存与增量推理"]
    D --> E["事件候选与判别缓存"]
    E --> F["精选 ai_dashboard.json"]
    F --> G["灰度 dashboard.png"]
    G --> H["HTTP 8765"]
    H --> I["Kindle / FBInk"]
    J["DeepSeek"] <--> D
    J <--> E
```

常规栏最多六个，另有一个探索栏。空栏会跳过，有内容的栏目每 60 秒轮播。自动更新默认以 30 分钟为目标周期，失败后默认等待 5 分钟重试，并保留上次成功发布的内容。

## 项目目录与文档

| 位置 | 用途 |
| --- | --- |
| `main.py`、`auto_update.py` | 统一入口、自动更新与恢复 |
| `news.py`、`collector.py`、`database.py`、`news_reader.py`、`news_preprocessor.py` | 抓取、并发入库、只读查询、时间窗与精确去重 |
| `ai_client.py`、`ai_classifier_v3.py`、`ai_database.py`、`ai_pipeline.py` | DeepSeek 请求、分类、历史结果导入与增量缓存 |
| `ai_events.py`、`ai_news_reader.py`、`generate_dashboard.py` | 事件判别、分栏精选、PNG 渲染 |
| `ai_news.py` | 独立的小样本及 API 连通性诊断 |
| `news_sources.json` | 唯一新闻源配置，发布副本含 79 个 RSS 类型条目和 1 个 Hacker News 条目 |
| `.env.example`、`user_profile.example.json`、`requirements.txt` | 配置模板及 Python 依赖 |
| `tests/`、`examples/` | 离线回归测试和合成快照 |
| [架构与模块](docs/architecture.md) | 模块职责、调用关系、SQLite 表、缓存键、输出文件 |
| [逐步操作与排障](docs/operations.md) | 采集到上屏、401、fingerprint、陈旧快照、RSS、端口及成本 |
| [Windows、RK3588 和 Kindle 部署](docs/deployment.md) | Ubuntu 24.04、字体、LAN、设备验收 |
| [开发、验证与发布](docs/development.md) | 离线演示、测试边界、发布检查、GitHub 手动命令 |

## 当前范围

当前流程从标题出发。模型输出可能出现误分类、漏合并或错合并。来源的连通性、响应格式和更新时间会变化。历史开发记录中的来源成功数、缓存命中率和 Kindle 上屏结果取决于当时的网络和数据。当前发布副本已做离线验收，真实 DeepSeek 连通性及完整自动更新、RK3588 实机和 Kindle 联调待复验。

后续计划包括正文抓取与深度解读、阅读反馈、板端长时间运行和 systemd 服务化。发布许可由项目所有者选择。
