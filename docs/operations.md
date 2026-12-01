# 操作手册

以下命令在项目根目录运行。Windows 可用 `.venv\Scripts\python.exe`，Ubuntu 可用 `.venv/bin/python` 代替 `python`。先创建本机 `.env` 与 `user_profile.json`，具体见 [README](../README.md)。

## 从采集到上屏

1. 查看 `news_sources.json`。`max_workers` 默认为 8，`articles_per_source` 为 20，`collection_interval` 为 1800 秒。用 `enabled` 控制单个源。首次运行可临时减少启用源，便于核对候选规模和费用。运行 `python -X utf8 collector.py` 拉取启用源并写入 `news.db`。`collector.py --loop` 只定期采集。
2. 运行 `python -X utf8 news_preprocessor.py --hours 24 --output preprocessed_incremental.json` 创建候选快照。用 `--as-of 2026-12-01T17:00:00+08:00` 回放时间点，用 `--url-only` 做仅 URL 的精确去重。回放依赖同一库中该时点已入库的文章。
3. 运行 `python -X utf8 ai_pipeline.py --input preprocessed_incremental.json` 预览分类缓存命中数和缺失数。确认后追加 `--run`，只对缺失新闻组执行 DeepSeek 推理并导入结果。保留输入与 `ai_jobs/` 以支持重试。
4. 运行 `python -X utf8 ai_events.py --input preprocessed_incremental.json` 预览候选对、命中和预计批次。确认后追加 `--run`。可以用 `--max-batches 1` 限制一轮新增判别，之后用原输入继续，直到 `剩余未判别` 为 0。
5. 运行 `python -X utf8 ai_news_reader.py --input preprocessed_incremental.json` 查看精选及栏数。确认后追加 `--publish` 原子写入 `ai_dashboard.json`。
6. 运行 `python -X utf8 generate_dashboard.py --once` 生成 `dashboard.png`，或直接运行 `generate_dashboard.py` 查看持续轮播。本机直接打开 PNG 检查中文、尺寸、实际条数和页脚数据时间。使用 `main.py` 提供 HTTP 并启动自动更新。

## 全量分类与历史导入

全量分类适合回放、调试或迁移此前保存的 V3 结果。下面的命令共用输入快照、画像、模型和批大小。全量分类可在 `--run` 之前先执行一次预览，`--max-batches 1` 可分次完成。导入需要与快照对应的文章库。

```console
python -X utf8 ai_classifier_v3.py --input preprocessed_incremental.json --output classified_news.json --model deepseek-flash --batch-size 20
python -X utf8 ai_classifier_v3.py --input preprocessed_incremental.json --output classified_news.json --model deepseek-flash --batch-size 20 --run
python -X utf8 ai_database.py --input preprocessed_incremental.json --result classified_news.json
python -X utf8 ai_database.py --input preprocessed_incremental.json --result classified_news.json --commit
```

导入预览核对 fingerprint、分批完整性、文章 ID 及内容对应关系。`--commit` 才写 AI 表。若更换模型或批次，手工导入仍可保存对应配置的历史记录。自动增量和精选读取固定的默认模型及批大小，两者必须用同一配置才能命中。

## 统一启动、停止与每轮验收

```console
python -X utf8 -u auto_update.py --once
python -X utf8 -u main.py
```

`auto_update.py --once` 适合单轮验收，`--loop` 适合仅运行后台更新。`main.py` 首先绑定 HTTP，并发运行完整更新和图像循环。检查自动更新日志出现 `[OK] 完整新闻更新成功`、`ai_dashboard.json` 的 `generated_at` 以及 PNG 页脚的快照时间。随后在浏览器和 Kindle 查看同一 URL。停止时按 `Ctrl+C`，调度会在当前步骤返回后检查停止信号。在同一目录内一次只启动一个完整更新进程，临时文件和任务目录是共享的。

## 常见故障

| 症状 | 检查与处理 |
| --- | --- |
| `401` 或缺少密钥 | 检查启动的是哪个项目目录的脚本，以及该目录下文件名是否为 `.env` 而非 `.env.txt`。检查 `DEEPSEEK_API_KEY=` 后的值是否为有效密钥，避免回显或发到聊天。旧副本的客户端可能优先读终端环境变量。发布副本仅用项目 `.env`。自行验收时可用 `python -X utf8 ai_news.py --smoke`，这会发出一次真实 API 请求。 |
| `402`、`429` 或请求超时 | 查余额、服务限流、网络与代理。分类和事件批次顺序执行。采集的 `max_workers` 只控制新闻源并发。已有完整批次和事件缓存会用于后续重试。 |
| `fingerprint` 不匹配 | 续跑需要原始输入字节、原画像及相同模型、Prompt 和批大小。手动分类改用新的 `--output` 以开始新任务。自动更新应保留匹配的 pending 和对应 `ai_jobs` 子目录。 |
| Pending 时间很旧 | 每轮先采集，再优先恢复旧 pending。一轮成功后才移除 pending，下一轮才生成新窗口。若明确放弃该批任务，先停止服务，将待处理快照及对应任务目录归档到 Git 仓库外，再启动并检查新时间。保留上一版展示文件。 |
| Kindle 看板看似正常但内容很旧 | 看页脚数据时间、JSON 的 `as_of_utc` 与 `generated_at`、更新日志各阶段。旧 PNG 仍可返回 200，页面日期更新也不能代替数据验收。新安装首次发布前 PNG 可能返回 503。 |
| 全部 RSS 失败或来源数下降 | 看每个来源的状态与 `source_checks`。检查网络、证书、RSS 地址、HTTP 状态和响应内容。`No RSS entries` 常见于 HTML 拦截页、空源或源迁移。旧开发记录的一次测试是 80 个源中 67 个成功，请用本机结果判断。 |
| 数据库只显示 565 条或停在旧日期 | 先核对终端相对路径与正在运行脚本所在的绝对目录。数据库按模块路径固定到项目根。然后比较 `published_at`、`first_seen`、`last_seen` 与最新 `collection_runs`。565 条是历史终端观察，发布副本未复制或复查原库。 |
| 8765 绑定失败 | PowerShell 用 `Get-NetTCPConnection -LocalPort 8765 -State Listen`，CMD 用 `netstat -ano`，Ubuntu 用 `ss -ltnp`。确认端口归属后再决定停止哪个进程。若主机本地可访问但 Kindle 不行，检查防火墙、子网、访客 Wi-Fi 隔离以及主机 IP。 |
| 中文字体错误或方框 | 检查微软雅黑或 Noto Sans CJK 是否可用。可用 `KINDLE_FONT` 与 `KINDLE_FONT_BOLD` 指定普通及粗体文件的绝对路径，修改后重启。 |

可以用下列命令只读检查**当前项目的**数据库。确保已有 `news.db`。

```console
python -X utf8 -c "import sys; from news_reader import connect_readonly; db = connect_readonly(); print(*(tuple(r) for r in db.execute(sys.argv[1])), sep=chr(10)); db.close()" "SELECT COUNT(*), MAX(published_at), MAX(first_seen), MAX(last_seen) FROM articles;"
python -X utf8 -c "import sys; from news_reader import connect_readonly; db = connect_readonly(); print(*(tuple(r) for r in db.execute(sys.argv[1])), sep=chr(10)); db.close()" "SELECT id, started_at, finished_at, success_sources, failed_sources, new_articles FROM collection_runs ORDER BY id DESC LIMIT 5;"
```

## API 成本与缓存

`ai_client.py` 按输入缓存命中、输入未命中和输出 Token 分别计费估算。公式为各类 Token 数乘对应每百万 Token 单价后求和，再除以一百万。脚本记录高峰与非高峰估计，实际费用以账户账单为准。分类报告和终端日志可查看 Token 数据。事件判别也会产生成本，价格随服务变动。[DeepSeek 模型与价格](https://api-docs.deepseek.com/quick_start/pricing/)

项目自己的 SQLite 缓存命中时可跳过请求。DeepSeek 的服务端输入缓存影响已发请求的单价。首次冷启动、改变编辑画像或 Prompt、大量新标题都会提高分类请求量。`ai_pipeline.py`、`ai_classifier_v3.py` 与 `ai_events.py` 默认先预览，`--run` 才会发请求。`ai_news.py` 默认会采样并推理，`--dry-run` 只读预览。`main.py` 和 `auto_update.py --once` 会真实联网。
