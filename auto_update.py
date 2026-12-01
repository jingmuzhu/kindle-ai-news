
"""
Kindle AI News
自动更新调度模块 V1.0.0

执行流程：
1. 新闻采集
2. 新闻预处理
3. AI增量分类
4. 事件语义去重
5. 精选新闻发布

支持：
- 周期性自动运行
- 中断恢复
- 失败后重试
- 保留上一次成功发布的新闻
"""

import argparse
import json
import subprocess
import sys
import time

from pathlib import Path
from datetime import datetime
from threading import Event

import collector

from database import init_db


BASE_DIR = Path(__file__).resolve().parent

# 独立于之前的实验文件
PENDING_INPUT = (
    BASE_DIR / "preprocessed_auto_pending.json"
)

TEMP_INPUT = (
    BASE_DIR / "preprocessed_auto_temp.json"
)

WINDOW_HOURS = 24

DEFAULT_INTERVAL = 1800

RETRY_INTERVAL = 300


class StopRequested(Exception):
    pass


# =========================
# 1. 日志输出
# =========================

def log(message):

    now = datetime.now().strftime(
        "%Y-%m-%d %H:%M:%S"
    )

    print(
        f"[{now}] [AutoUpdate] {message}",
        flush=True
    )


# =========================
# 2. 检查停止信号
# =========================

def check_stop(stop_event):

    if stop_event.is_set():
        raise StopRequested()


# =========================
# 3. 执行子程序
# =========================

def run_step(
    name,
    script,
    args,
    stop_event
):

    check_stop(stop_event)

    log(f"开始：{name}")

    start = time.monotonic()

    command = [
        sys.executable,
        "-X",
        "utf8",
        "-u",
        str(BASE_DIR / script),
        *map(str, args)
    ]

    subprocess.run(
        command,
        cwd=BASE_DIR,
        check=True
    )

    elapsed = time.monotonic() - start

    log(f"完成：{name}，耗时 {elapsed:.2f}s")


# =========================
# 4. 新闻采集
# =========================

def collect_news(config, stop_event):

    check_stop(stop_event)

    log("开始新闻采集")

    init_db()

    result = collector.collect_once(config)

    if result["success_sources"] == 0:

        raise RuntimeError(
            "全部新闻源采集失败，"
            "保留上一版新闻快照"
        )

    log(
        f"采集成功来源："
        f"{result['success_sources']}，"
        f"失败来源："
        f"{result['failed_sources']}，"
        f"新增新闻："
        f"{result['new_articles']}"
    )

    return result


# =========================
# 5. 新闻快照管理
# =========================

def prepare_snapshot(stop_event):

    check_stop(stop_event)

    # 上一轮失败时继续使用原来的输入，
    # 避免破坏AI任务的Fingerprint。
    if PENDING_INPUT.exists():

        log("发现未完成的历史任务，恢复原快照")

        data = json.loads(
            PENDING_INPUT.read_text(
                encoding="utf-8-sig"
            )
        )

        if not data.get("groups"):

            raise ValueError(
                "历史待处理快照为空"
            )

        log(
            f"恢复新闻组：{len(data['groups'])}"
        )

        return PENDING_INPUT

    # 生成新的临时快照
    run_step(
        "新闻预处理",
        "news_preprocessor.py",
        [
            "--hours",
            WINDOW_HOURS,
            "--output",
            TEMP_INPUT
        ],
        stop_event
    )

    data = json.loads(
        TEMP_INPUT.read_text(
            encoding="utf-8-sig"
        )
    )

    groups = data.get("groups")

    if not isinstance(groups, list) or not groups:

        raise ValueError(
            "没有有效候选新闻，"
            "不发布新的快照"
        )

    # 预处理完成后再原子替换
    TEMP_INPUT.replace(PENDING_INPUT)

    log(f"候选新闻组：{len(groups)}")

    log(f"快照时间：{data['as_of_utc']}")

    return PENDING_INPUT


# =========================
# 6. AI增量分类
# =========================

def classify_news(
    input_path,
    stop_event
):

    run_step(
        "AI增量分类与翻译",
        "ai_pipeline.py",
        [
            "--input",
            input_path,
            "--run"
        ],
        stop_event
    )


# =========================
# 7. 事件语义去重
# =========================

def deduplicate_news(
    input_path,
    stop_event
):

    run_step(
        "事件级语义去重",
        "ai_events.py",
        [
            "--input",
            input_path,
            "--run"
        ],
        stop_event
    )


# =========================
# 8. 发布精选新闻
# =========================

def publish_news(
    input_path,
    stop_event
):

    run_step(
        "AI精选新闻发布",
        "ai_news_reader.py",
        [
            "--input",
            input_path,
            "--publish"
        ],
        stop_event
    )


# =========================
# 9. 完整更新流程
# =========================

def update_once(config, stop_event):

    start = time.monotonic()

    log("=" * 50)

    log("开始新一轮完整新闻更新")

    # Step 1: 新闻采集
    collect_news(
        config,
        stop_event
    )

    # Step 2: 创建或恢复快照
    input_path = prepare_snapshot(
        stop_event
    )

    # Step 3: AI增量分类
    classify_news(
        input_path,
        stop_event
    )

    # Step 4: 事件去重
    deduplicate_news(
        input_path,
        stop_event
    )

    # Step 5: 发布精选新闻
    publish_news(
        input_path,
        stop_event
    )

    # 所有步骤成功后才清除待处理快照。
    # SQLite及ai_jobs中的历史结果均保留。
    PENDING_INPUT.unlink(missing_ok=True)

    elapsed = time.monotonic() - start

    log(
        f"[OK] 完整新闻更新成功，"
        f"总耗时 {elapsed:.2f}s"
    )

    log("=" * 50)


# =========================
# 10. 周期性自动调度
# =========================

def update_forever(stop_event):

    log("自动更新服务已启动")

    interval = DEFAULT_INTERVAL

    while not stop_event.is_set():

        start = time.monotonic()

        success = False

        try:

            config = collector.load_config()

            configured_interval = int(
                config.get(
                    "collection_interval",
                    DEFAULT_INTERVAL
                )
            )

            if configured_interval <= 0:

                raise ValueError(
                    "collection_interval 必须为正数"
                )

            interval = configured_interval

            update_once(
                config,
                stop_event
            )

            success = True

        except StopRequested:

            break

        except Exception as error:

            log(f"[Error] 更新失败：{error}")

            log(
                "保留上一版展示快照及"
                "未完成的任务进度"
            )

        if stop_event.is_set():

            break

        if success:

            elapsed = time.monotonic() - start

            delay = max(
                60,
                interval - elapsed
            )

        else:

            delay = max(
                60,
                min(
                    interval,
                    RETRY_INTERVAL
                )
            )

        log(
            f"下次更新将在 "
            f"{delay:.0f} 秒后开始"
        )

        # 与 time.sleep 不同，
        # Event.wait 可以被停止信号唤醒。
        stop_event.wait(delay)

    log("自动更新服务已停止")


# =========================
# 11. 独立测试入口
# =========================

def main():

    parser = argparse.ArgumentParser()

    mode = parser.add_mutually_exclusive_group()

    mode.add_argument(
        "--once",
        action="store_true",
        help="执行一次完整更新"
    )

    mode.add_argument(
        "--loop",
        action="store_true",
        help="持续自动更新"
    )

    args = parser.parse_args()

    stop_event = Event()

    try:

        if args.loop:

            update_forever(stop_event)

        elif args.once:

            config = collector.load_config()

            update_once(
                config,
                stop_event
            )

        else:

            parser.print_help()

    except KeyboardInterrupt:

        stop_event.set()

        log("用户停止更新")

        sys.exit(130)

    except Exception as error:

        log(f"[Error] {error}")

        sys.exit(1)


if __name__ == "__main__":

    main()
