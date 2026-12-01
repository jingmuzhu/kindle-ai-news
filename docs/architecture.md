# 架构与代码模块

`main.py` 在一个进程内启动 HTTP 线程和更新线程，前台负责渲染。`auto_update.py` 通过子进程执行各阶段脚本，统一传入同一个快照路径。核心脚本留在根目录，默认数据库、配置、任务目录和输出仍以脚本所在目录为基准。从其他工作目录调用时，显式传入的相对 CLI 路径按执行位置解析。

| 模块 | 具体职责 |
| --- | --- |
| `news.py` | `get()` 管理 HTTP 超时及部分状态重试。`fetch_rss()` 用 feedparser 解析 RSS 或 Atom。`fetch_hackernews()` 获取热门 ID 后按数量上限读取条目。统一返回标题、链接与原始发布时间。 |
| `collector.py` | 加载 `news_sources.json`，过滤停用源，用线程池执行 `fetch_one()`。协调数据库单连接写入，记录每轮结果和各源耗时。独立运行可单次或循环采集。 |
| `database.py` | 初始化采集表和索引，连接启用 SQLite WAL 与外键。`save_articles()` 规范发布时间，按来源和链接或标题判重，重复观察更新 `last_seen`。 |
| `news_reader.py` | 用 SQLite `mode=ro` 读取项目库。为预处理和 AI 流程提供只读连接，也保留按采集类别读取新闻与计数的辅助函数。 |
| `news_preprocessor.py` | 查询 `(as_of − hours, as_of]` 内且当时已入库的记录。有效发布时间优先，缺失时用首次采集时间。规范化 URL 与标题，通过并查集归并相同键，保留代表文章、成员文章和来源。校验原文章 ID 完整性。 |
| `ai_client.py` | 从项目 `.env` 读取密钥，调用 DeepSeek Chat Completions，禁止鉴权请求重定向。请求 JSON 对象，验证结束原因、JSON 与 Token 用量，按 Token 类型估算价格。 |
| `ai_classifier_v3.py` | 根据标题、来源、时间和编辑偏好翻译标题并判定类别、标签、推荐、置信度与三个评分。逐批校验 ID 和字段并原子保存 checkpoint。六个常规类别为国内时政、国际政治、财经金融、AI科技、电力能源、综合资讯，第七类为其他。 |
| `ai_database.py` | 校验分类报告、快照与原始文章对应关系。写入运行、分析及文章关联表，并提供配置哈希和新闻组级缓存查询。 |
| `ai_pipeline.py` | 先核对快照的文章与现有库，再扫描分类缓存。固定本次缺失组到任务目录，调用分类器和导入器，最后复查缺失组是否归零。新库尚无 AI 表时按冷缓存处理。 |
| `ai_events.py` | 对可能展示的条目做双字符片段 Bigram/Dice 与标签召回，取每条 Top-K 并补入高标题相似度的候选对。DeepSeek 在 `duplicate`、`distinct`、`uncertain` 中三选一，逐批保存判别结果。合并需要与已保留代表有直接重复判定，避免沿 A–B–C 链条盲目合并。 |
| `ai_news_reader.py` | 将当前快照的文章与分类缓存拼为可展示条目，应用事件去重。常规栏目按 `0.55 × 相关性 + 0.45 × 重要性` 排序，每栏最多 12 条。探索栏只取尚未入选、探索分至少 70 且置信度达标的条目，同主题最多 3 条，全栏最多 12 条。用临时文件原子替换精选 JSON。 |
| `generate_dashboard.py` | 每分钟读取精选 JSON，按栏轮播。用 Pillow 测量中文标题宽度，最多显示三行标题并按可用高度填充文章。页脚显示快照时间。先写临时灰度图，再原子替换 `dashboard.png`。 |
| `auto_update.py` | 采集、创建或恢复 pending、增量分类、事件去重、精选发布。任一步失败就保留 pending 和上一版展示，成功才清理 pending。 |
| `main.py` | 监听 `0.0.0.0:8765`，仅处理 `GET /dashboard.png`。成功响应带 `Cache-Control: no-store`。图未生成时返回 503，其他路径返回 404。按 Ctrl+C 通知更新线程并关闭 HTTP。 |
| `ai_news.py` | 独立诊断，从只读库选小样本，默认以标题、来源与时间做事件概述试验。`--dry-run` 仅显示候选。`--smoke` 发出最小真实 DeepSeek 请求。正式自动链路使用 V3 分类器与 `ai_events.py`。 |

## SQLite 表

| 表 | 行粒度与作用 |
| --- | --- |
| `articles` | 每来源及文章身份一条，`article_key` 唯一。保存标题、链接、类别、语言、原始日期、标准化日期及首次和最近采集时间。 |
| `collection_runs` | 每轮采集一条，汇总起止时间、来源成功失败、抓取数和新增数。 |
| `source_checks` | 每轮中每个来源一条，用 `run_id` 关联采集轮次，记录状态、数量、耗时和错误。 |
| `ai_runs` | 每次已导入分类任务一条，用分类 `fingerprint` 作主键，记录配置、报告哈希、用量和时间。 |
| `ai_analysis` | 每次已导入任务的每个新闻组一条，保存入参、翻译标题、类别、标签、三个评分和推荐依据。 |
| `ai_analysis_articles` | 分析与原文章的关联，用 `(analysis_id, article_id)` 作主键，并标记代表文章。 |
| `ai_event_pairs` | 每个唯一新闻对及推理配置一条，保存输入、决定、理由、请求 ID 和判别时间。 |

采集阶段初始化前三张表。分类报告正式导入时创建三个分类表。第一个事件判别批次提交时建立 `ai_event_pairs`，没有候选对时该表可以尚未存在。

## 身份、缓存和恢复

| 标识 | 组成和作用 |
| --- | --- |
| `article_key` | SHA-256 哈希，输入为来源名与链接，缺链接时用小写并折叠空白的标题。 |
| 分类 `fingerprint` | 快照原始字节哈希、画像内容、模型、批大小、Prompt 版本和正文及输出上限。保护分类 checkpoint 的批次顺序与输入一致性。 |
| 分析 `config_hash` | 规范 JSON 的 SHA-256。包含画像、模型、Prompt、批大小、输出上限以及缓存与推理版本。 |
| 分析 `cache_key` | `config_hash` 与分类器实际单组入参的哈希。入参包括代表标题、组内标题、来源、代表发布时间。临时 `group_id` 变化仍可命中。 |
| 增量 `job_id` | 完整快照原始字节哈希加 `config_hash`。对应 `ai_jobs/<job_id>/`，内有固定的 `pending_news.json` 与 `classified_pending.json`。 |
| 事件 `cache_key` | 对新闻对的两个载荷作稳定排序，再和模型、Prompt 版本及正文、输出上限一起哈希。载荷含译名、原名、来源、发布时间，缺发布时间时含首次观察时间。 |

`preprocessed_auto_pending.json` 固定自动更新输入。分类 checkpoint 逐批更新，事件结果逐批写 SQLite。`ai_dashboard.json` 和 `dashboard.png` 各自原子发布，图像在下一个渲染周期读取 JSON。数据库、任务、快照和图片均为本机运行状态。
