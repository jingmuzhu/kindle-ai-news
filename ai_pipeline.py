
"""
Kindle AI News
增量推理流水线 V1.0.0

功能：
1. 读取最新候选新闻
2. 查询 SQLite AI 缓存
3. 提取尚未分析的新闻
4. 调用 V3 分类器进行增量推理
5. 将新增分析结果导入 SQLite
6. 支持断点恢复和无费用预览
"""

import argparse
import hashlib
import json
import subprocess
import sys

from pathlib import Path
from contextlib import closing

import ai_classifier_v3 as classifier

from news_reader import connect_readonly

from ai_database import (
    make_config_hash,
    make_cache_key,
    get_cached_analysis,
    verify_database_articles,
    hash_json
)


BASE_DIR = Path(__file__).resolve().parent

JOB_DIR = BASE_DIR / "ai_jobs"

DEFAULT_INPUT = (
    BASE_DIR / "preprocessed_incremental.json"
)

MODEL = "deepseek-flash"

BATCH_SIZE = 20


# =========================
# 1. JSON 文件工具
# =========================

def read_json(path):

    return json.loads(
        Path(path).read_text(
            encoding="utf-8-sig"
        )
    )


def save_json_atomic(path, data):

    path = Path(path)

    temp = path.with_suffix(
        path.suffix + ".tmp"
    )

    temp.write_text(
        json.dumps(
            data,
            ensure_ascii=False,
            indent=2
        ),
        encoding="utf-8"
    )

    temp.replace(path)


# =========================
# 2. 查询新闻缓存
# =========================

def scan_cache(groups, config_hash):

    hits = []
    misses = []

    with closing(connect_readonly()) as conn:
        conn.execute("BEGIN")

        # 提前校验新闻是否仍存在于数据库，
        # 避免花费 Token 后才发现无法入库。
        verify_database_articles(
            conn,
            [{"group": g} for g in groups]
        )

        # 全新数据库尚未导入过 AI 结果，所有新闻组均为缓存未命中。
        cache_exists = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='ai_analysis'"
        ).fetchone()
        if not cache_exists:
            return hits, list(groups)

        for group in groups:

            cached = get_cached_analysis(
                conn,
                group,
                config_hash
            )

            if cached is not None:

                hits.append({
                    "group": group,
                    "analysis": cached
                })

            else:

                misses.append(group)

    return hits, misses


# =========================
# 3. 输出缓存统计
# =========================

def print_cache_statistics(hits, misses):

    total = len(hits) + len(misses)

    rate = (
        len(hits) / total * 100
        if total else 0
    )

    batches = (
        len(misses) + BATCH_SIZE - 1
    ) // BATCH_SIZE

    print("\n========== CACHE STATISTICS ==========")

    print("候选新闻组:", total)

    print("缓存命中:", len(hits))

    print("缓存未命中:", len(misses))

    print(f"缓存命中率: {rate:.2f}%")

    print("预计新增推理批次:", batches)


# =========================
# 4. 创建增量推理任务
# =========================

def create_job(
    data,
    input_bytes,
    misses,
    config_hash
):

    # 相同输入快照和推理配置，
    # 产生相同的任务目录。
    job_id = hash_json({
        "input_hash": hashlib.sha256(
            input_bytes
        ).hexdigest(),
        "config_hash": config_hash
    })

    job_path = JOB_DIR / job_id

    job_path.mkdir(
        parents=True,
        exist_ok=True
    )

    pending_path = (
        job_path / "pending_news.json"
    )

    result_path = (
        job_path / "classified_pending.json"
    )

    if pending_path.exists():

        print("\n[Resume] 发现历史增量任务")

        pending = read_json(pending_path)

        original_groups = {
            g["group_id"]: g
            for g in data["groups"]
        }

        pending_groups = pending["groups"]

        if (
            not pending_groups
            or pending["as_of_utc"] != data["as_of_utc"]
            or len({
                g["group_id"]
                for g in pending_groups
            }) != len(pending_groups)
            or any(
                original_groups.get(g["group_id"]) != g
                for g in pending_groups
            )
        ):

            raise ValueError(
                "历史增量任务与当前快照不一致"
            )

        print(
            "固定任务新闻数量:",
            len(pending_groups)
        )

    else:

        if result_path.exists():

            raise ValueError(
                "存在分类结果但缺少对应输入快照"
            )

        pending = {
            "version": "incremental-v1",
            "as_of_utc": data["as_of_utc"],
            "window_hours": data["window_hours"],
            "groups": misses
        }

        save_json_atomic(
            pending_path,
            pending
        )

        print("\n[New Job] 创建增量推理任务")

        print(
            "新增待分析新闻:",
            len(misses)
        )

    print("任务目录:", job_path)

    return pending_path, result_path


# =========================
# 5. 执行 V3 分类器
# =========================

def run_classifier(
    pending_path,
    result_path
):

    command = [
        sys.executable,
        "-X",
        "utf8",
        str(BASE_DIR / "ai_classifier_v3.py"),
        "--input",
        str(pending_path),
        "--output",
        str(result_path),
        "--model",
        MODEL,
        "--batch-size",
        str(BATCH_SIZE),
        "--run"
    ]

    print(
        "\n========== INCREMENTAL INFERENCE ==========",
        flush=True
    )

    subprocess.run(
        command,
        cwd=BASE_DIR,
        check=True
    )


# =========================
# 6. 导入新增 AI 分析结果
# =========================

def run_import(
    pending_path,
    result_path
):

    command = [
        sys.executable,
        "-X",
        "utf8",
        str(BASE_DIR / "ai_database.py"),
        "--input",
        str(pending_path),
        "--result",
        str(result_path),
        "--commit"
    ]

    print(
        "\n========== DATABASE IMPORT ==========",
        flush=True
    )

    subprocess.run(
        command,
        cwd=BASE_DIR,
        check=True
    )


# =========================
# 7. 主程序
# =========================

def main():

    parser = argparse.ArgumentParser(
        description="Kindle AI 新闻增量推理"
    )

    parser.add_argument(
        "--input",
        type=Path,
        default=DEFAULT_INPUT
    )

    parser.add_argument(
        "--run",
        action="store_true",
        help="正式执行增量推理"
    )

    args = parser.parse_args()

    input_bytes = args.input.read_bytes()

    data = json.loads(
        input_bytes.decode("utf-8-sig")
    )

    groups = data["groups"]

    if len({
        g["group_id"]
        for g in groups
    }) != len(groups):

        raise ValueError(
            "输入存在重复 group_id"
        )

    profile = read_json(
        BASE_DIR / "user_profile.json"
    )

    config_hash = make_config_hash(
        model=MODEL,
        profile=profile,
        batch_size=BATCH_SIZE
    )

    print("========== AI PIPELINE ==========")

    print("Input:", args.input)

    print("Model:", MODEL)

    print("Prompt:", classifier.PROMPT_VERSION)

    print("Config hash:", config_hash)

    # 第一次查询缓存
    hits, misses = scan_cache(
        groups,
        config_hash
    )

    print_cache_statistics(
        hits,
        misses
    )

    # 默认只预览，不产生 API 费用。
    if not args.run:

        print(
            "\n[Dry Run] 未调用 DeepSeek API"
        )

        return

    # 全部命中，直接结束。
    if not misses:

        print(
            "\n[OK] 全部命中缓存，无需新增推理"
        )

        return

    # 创建或恢复固定的增量任务
    pending_path, result_path = create_job(
        data,
        input_bytes,
        misses,
        config_hash
    )

    # 增量推理
    run_classifier(
        pending_path,
        result_path
    )

    # 将结果持久化到数据库
    run_import(
        pending_path,
        result_path
    )

    # 再次查询缓存，检查本次流水线是否完整。
    final_hits, final_misses = scan_cache(
        groups,
        config_hash
    )

    print("\n========== FINAL CHECK ==========")

    print("分析前缓存命中:", len(hits))

    print("分析后缓存命中:", len(final_hits))

    print(
        "本次消除的缓存缺失:",
        len(misses) - len(final_misses)
    )

    print(
        "剩余未分析新闻:",
        len(final_misses)
    )

    if final_misses:

        raise RuntimeError(
            "增量推理结束后仍存在未分析新闻"
        )

    print("\n[OK] 增量推理流水线执行完成")


if __name__ == "__main__":

    try:

        main()

    except KeyboardInterrupt:

        print(
            "\n[Stopped] 已保存的任务进度仍然有效"
        )

        sys.exit(130)

    except Exception as error:

        print(
            f"[Error] {error}",
            file=sys.stderr
        )

        sys.exit(1)
