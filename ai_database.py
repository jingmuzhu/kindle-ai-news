
"""
Kindle AI News
AI 结果持久化模块 V1.0.0

功能：
1. 创建 AI 数据表
2. 导入历史分类结果
3. 校验任务指纹与原始新闻
4. 防止重复导入
5. 提供新闻级缓存查询接口

本模块不会调用 DeepSeek API。
"""

import argparse
import hashlib
import json
import sqlite3
import sys

from pathlib import Path
from contextlib import closing

from database import DB_PATH, connect_db, now_utc

import ai_classifier_v3 as classifier


BASE_DIR = Path(__file__).resolve().parent

DEFAULT_INPUT = (
    BASE_DIR / "preprocessed_news_sources_v2_24h.json"
)

DEFAULT_RESULT = (
    BASE_DIR / "classified_v3_20261201_1546_24h.json"
)


# =========================
# 1. 数据表定义
# =========================

SCHEMA = """
CREATE TABLE IF NOT EXISTS ai_runs (
    fingerprint TEXT PRIMARY KEY,
    config_hash TEXT NOT NULL,
    report_hash TEXT NOT NULL,

    model TEXT NOT NULL,
    prompt_version TEXT NOT NULL,
    batch_size INTEGER NOT NULL,

    input_file TEXT NOT NULL,
    input_as_of TEXT NOT NULL,
    total_groups INTEGER NOT NULL,
    total_batches INTEGER NOT NULL,

    prompt_tokens INTEGER NOT NULL,
    completion_tokens INTEGER NOT NULL,
    usage_json TEXT NOT NULL,

    created_at TEXT NOT NULL,
    finished_at TEXT NOT NULL,
    imported_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ai_analysis (
    id INTEGER PRIMARY KEY AUTOINCREMENT,

    run_fingerprint TEXT NOT NULL,
    group_id INTEGER NOT NULL,

    cache_key TEXT NOT NULL,
    config_hash TEXT NOT NULL,
    input_json TEXT NOT NULL,

    title_zh TEXT NOT NULL,
    primary_category TEXT NOT NULL,
    tags_json TEXT NOT NULL,

    importance_score INTEGER NOT NULL
        CHECK(importance_score BETWEEN 0 AND 100),

    relevance_score INTEGER NOT NULL
        CHECK(relevance_score BETWEEN 0 AND 100),

    exploration_score INTEGER NOT NULL
        CHECK(exploration_score BETWEEN 0 AND 100),

    confidence TEXT NOT NULL
        CHECK(confidence IN ('high', 'medium', 'low')),

    recommended INTEGER NOT NULL
        CHECK(recommended IN (0, 1)),

    reason TEXT NOT NULL,
    exploration_reason TEXT NOT NULL,

    analyzed_at TEXT NOT NULL,

    UNIQUE(run_fingerprint, group_id),

    FOREIGN KEY(run_fingerprint)
        REFERENCES ai_runs(fingerprint)
);

CREATE TABLE IF NOT EXISTS ai_analysis_articles (
    analysis_id INTEGER NOT NULL,
    article_id INTEGER NOT NULL,

    is_representative INTEGER NOT NULL
        CHECK(is_representative IN (0, 1)),

    PRIMARY KEY(analysis_id, article_id),

    FOREIGN KEY(analysis_id)
        REFERENCES ai_analysis(id),

    FOREIGN KEY(article_id)
        REFERENCES articles(id)
);

CREATE INDEX IF NOT EXISTS idx_ai_cache_key
    ON ai_analysis(cache_key);

CREATE INDEX IF NOT EXISTS idx_ai_category
    ON ai_analysis(primary_category);

CREATE INDEX IF NOT EXISTS idx_ai_exploration
    ON ai_analysis(exploration_score);

CREATE INDEX IF NOT EXISTS idx_ai_article_id
    ON ai_analysis_articles(article_id);

CREATE INDEX IF NOT EXISTS idx_ai_config_hash
    ON ai_analysis(config_hash);
"""


# =========================
# 2. JSON 与哈希工具
# =========================

def canonical_json(data):

    return json.dumps(
        data,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":")
    )


def hash_json(data):

    text = canonical_json(data)

    return hashlib.sha256(
        text.encode("utf-8")
    ).hexdigest()


def read_json(path):

    return json.loads(
        Path(path).read_text(encoding="utf-8-sig")
    )


# =========================
# 3. 推理配置指纹
# =========================

def make_config_hash(
    model,
    profile,
    batch_size
):

    config = {
        "cache_version": 1,
        "model": model,
        "profile": profile,
        "prompt_version": classifier.PROMPT_VERSION,
        "system_prompt": classifier.SYSTEM_PROMPT,
        "batch_size": batch_size,
        "max_tokens": 4096,
        "inference_version": "classifier-v3"
    }

    return hash_json(config)


# =========================
# 4. 新闻组级缓存指纹
# =========================

def get_group_payload(group):

    payload = classifier.build_batch_input(
        [group]
    )[0].copy()

    # group_id 是当前快照中的临时标识，
    # 不作为永久缓存身份。
    payload.pop("group_id", None)

    return payload


def make_cache_key(group, config_hash):

    return hash_json({
        "config_hash": config_hash,
        "input": get_group_payload(group)
    })


def get_cached_analysis(
    conn,
    group,
    config_hash
):

    cache_key = make_cache_key(
        group,
        config_hash
    )

    row = conn.execute(
        """
        SELECT *
        FROM ai_analysis
        WHERE cache_key = ?
          AND config_hash = ?
        ORDER BY analyzed_at DESC, id DESC
        LIMIT 1
        """,
        (cache_key, config_hash)
    ).fetchone()

    return dict(row) if row else None


# =========================
# 5. 校验历史分类文件
# =========================

def prepare_import(input_path, result_path):

    input_bytes = Path(input_path).read_bytes()

    data = json.loads(
        input_bytes.decode("utf-8-sig")
    )

    report = read_json(result_path)

    profile = read_json(
        BASE_DIR / "user_profile.json"
    )

    if report["complete"] is not True:

        raise ValueError(
            "分类任务尚未全部完成"
        )

    if report["prompt_version"] != classifier.PROMPT_VERSION:

        raise ValueError(
            "Prompt 版本不匹配"
        )

    model = report["model"]
    batch_size = report["batch_size"]

    if type(batch_size) is not int or batch_size <= 0:

        raise ValueError("无效的 batch_size")

    # 复用分类程序原有的任务指纹算法
    expected_fingerprint = classifier.make_fingerprint(
        input_bytes,
        profile,
        model,
        batch_size
    )

    if expected_fingerprint != report["fingerprint"]:

        raise ValueError(
            "历史任务指纹不匹配。"
            "请检查预处理文件、Prompt 和用户配置是否为原版本。"
        )

    if report["input_as_of"] != data["as_of_utc"]:

        raise ValueError("输入时间快照不一致")

    groups = data["groups"]

    by_id = {
        g["group_id"]: g
        for g in groups
    }

    if len(by_id) != len(groups):

        raise ValueError("预处理文件存在重复 group_id")

    if len(groups) != report["total_groups"]:

        raise ValueError("新闻组数量不一致")

    expected_batches = [
        groups[i:i + batch_size]
        for i in range(0, len(groups), batch_size)
    ]

    batches = report["batches"]

    if not (
        len(batches)
        == len(expected_batches)
        == report["total_batches"]
    ):

        raise ValueError("批次数量不一致")

    config_hash = make_config_hash(
        model,
        profile,
        batch_size
    )

    records = []
    seen = set()
    seen_articles = set()

    for index, batch in enumerate(batches, start=1):

        if batch["batch_index"] != index:

            raise ValueError(
                f"批次顺序错误: {index}"
            )

        items = batch["items"]
        expected = expected_batches[index - 1]

        # 复用 V3 原有的结构化输出校验函数
        verified = classifier.validate_results(
            {"items": items},
            expected
        )

        original_items = {
            item["group_id"]: item
            for item in items
        }

        for item in verified:

            gid = item["group_id"]

            if gid in seen:

                raise ValueError(
                    f"重复 group_id: {gid}"
                )

            seen.add(gid)

            group = by_id[gid]

            article_ids = group["article_ids"]

            member_ids = [
                a["id"] for a in group["articles"]
            ]

            if (
                len(article_ids) != len(set(article_ids))
                or sorted(member_ids) != sorted(article_ids)
                or group["representative_id"] not in article_ids
                or seen_articles.intersection(article_ids)
            ):

                raise ValueError(
                    f"原始新闻组结构错误: {gid}"
                )

            seen_articles.update(article_ids)

            if sorted(original_items[gid]["article_ids"]) != sorted(article_ids):

                raise ValueError(
                    f"文章关联不一致: {gid}"
                )

            records.append({
                "group": group,
                "item": item,
                "cache_key": make_cache_key(
                    group,
                    config_hash
                ),
                "input_json": canonical_json(
                    get_group_payload(group)
                ),
                "analyzed_at": batch["finished_at"]
            })

    if seen != set(by_id):

        raise ValueError("存在未完成分析的新闻组")

    return report, config_hash, records


# =========================
# 6. 校验数据库原始记录
# =========================

def verify_database_articles(conn, records):

    checked = set()

    for record in records:

        for article in record["group"]["articles"]:

            aid = article["id"]

            if aid in checked:
                continue

            row = conn.execute(
                """
                SELECT id, source, title, url,
                       published_at, first_seen
                FROM articles
                WHERE id = ?
                """,
                (aid,)
            ).fetchone()

            if row is None:

                raise ValueError(
                    f"数据库缺少文章 ID: {aid}"
                )

            # 防止数据库重建后，旧文章 ID
            # 意外指向其他新闻。
            for field in (
                "source",
                "title",
                "url",
                "published_at",
                "first_seen"
            ):

                if row[field] != article[field]:

                    raise ValueError(
                        f"文章 {aid} 的 {field} 与快照不一致"
                    )

            checked.add(aid)

    return len(checked)


# =========================
# 7. 汇总 API 使用量
# =========================

def summarize_usage(report):

    fields = (
        "prompt_tokens",
        "completion_tokens",
        "prompt_cache_hit_tokens",
        "prompt_cache_miss_tokens",
        "elapsed_seconds",
        "estimated_usd_peak",
        "estimated_usd_off_peak"
    )

    return {
        field: sum(
            batch["usage"].get(field, 0)
            for batch in report["batches"]
        )
        for field in fields
    }


# =========================
# 8. 导入 AI 结果
# =========================

def import_results(
    conn,
    report,
    config_hash,
    records
):

    fingerprint = report["fingerprint"]
    report_hash = hash_json(report)
    usage = summarize_usage(report)

    inserted = 0
    linked = 0

    # 事务：任意一条写入失败，全部回滚。
    with conn:

        conn.execute("BEGIN IMMEDIATE")

        verify_database_articles(
            conn,
            records
        )

        existing = conn.execute(
            """
            SELECT report_hash
            FROM ai_runs
            WHERE fingerprint = ?
            """,
            (fingerprint,)
        ).fetchone()

        if existing:

            if existing["report_hash"] != report_hash:

                raise ValueError(
                    "相同任务指纹对应不同结果文件"
                )

            counts = conn.execute(
                """
                SELECT COUNT(*) AS n
                FROM ai_analysis
                WHERE run_fingerprint = ?
                """,
                (fingerprint,)
            ).fetchone()["n"]

            link_count = conn.execute(
                """
                SELECT COUNT(*) AS n
                FROM ai_analysis_articles AS l
                JOIN ai_analysis AS a
                  ON a.id = l.analysis_id
                WHERE a.run_fingerprint = ?
                """,
                (fingerprint,)
            ).fetchone()["n"]

            expected_links = sum(
                len(r["group"]["article_ids"])
                for r in records
            )

            if (
                counts != len(records)
                or link_count != expected_links
            ):

                raise ValueError(
                    "历史导入记录不完整，请检查数据库"
                )

            print("[Skip] 本任务已经完整导入")

            return 0, 0

        # 保存任务记录
        conn.execute(
            """
            INSERT INTO ai_runs (
                fingerprint,
                config_hash,
                report_hash,
                model,
                prompt_version,
                batch_size,
                input_file,
                input_as_of,
                total_groups,
                total_batches,
                prompt_tokens,
                completion_tokens,
                usage_json,
                created_at,
                finished_at,
                imported_at
            )
            VALUES (
                ?, ?, ?, ?, ?, ?, ?, ?,
                ?, ?, ?, ?, ?, ?, ?, ?
            )
            """,
            (
                fingerprint,
                config_hash,
                report_hash,
                report["model"],
                report["prompt_version"],
                report["batch_size"],
                report["input_file"],
                report["input_as_of"],
                report["total_groups"],
                report["total_batches"],
                usage["prompt_tokens"],
                usage["completion_tokens"],
                canonical_json(usage),
                report["created_at"],
                report["updated_at"],
                now_utc()
            )
        )

        for record in records:

            group = record["group"]
            item = record["item"]

            cursor = conn.execute(
                """
                INSERT INTO ai_analysis (
                    run_fingerprint,
                    group_id,
                    cache_key,
                    config_hash,
                    input_json,
                    title_zh,
                    primary_category,
                    tags_json,
                    importance_score,
                    relevance_score,
                    exploration_score,
                    confidence,
                    recommended,
                    reason,
                    exploration_reason,
                    analyzed_at
                )
                VALUES (
                    ?, ?, ?, ?, ?, ?, ?, ?,
                    ?, ?, ?, ?, ?, ?, ?, ?
                )
                """,
                (
                    fingerprint,
                    group["group_id"],
                    record["cache_key"],
                    config_hash,
                    record["input_json"],
                    item["title_zh"],
                    item["primary_category"],
                    canonical_json(item["tags"]),
                    item["importance_score"],
                    item["relevance_score"],
                    item["exploration_score"],
                    item["confidence"],
                    int(item["recommended"]),
                    item["reason"],
                    item["exploration_reason"],
                    record["analyzed_at"]
                )
            )

            analysis_id = cursor.lastrowid

            inserted += 1

            for aid in group["article_ids"]:

                conn.execute(
                    """
                    INSERT INTO ai_analysis_articles (
                        analysis_id,
                        article_id,
                        is_representative
                    )
                    VALUES (?, ?, ?)
                    """,
                    (
                        analysis_id,
                        aid,
                        int(
                            aid == group["representative_id"]
                        )
                    )
                )

                linked += 1

    return inserted, linked


# =========================
# 9. 数据库状态检查
# =========================

def print_statistics(conn):

    print("\n========== AI DATABASE ==========")

    for table in (
        "articles",
        "ai_runs",
        "ai_analysis",
        "ai_analysis_articles"
    ):

        count = conn.execute(
            f"SELECT COUNT(*) FROM {table}"
        ).fetchone()[0]

        print(f"{table}: {count}")

    print("\n========== AI CATEGORY ==========")

    rows = conn.execute(
        """
        SELECT
            primary_category,
            COUNT(*) AS total,
            SUM(recommended) AS recommended
        FROM ai_analysis
        GROUP BY primary_category
        ORDER BY total DESC
        """
    )

    for row in rows:

        print(
            f"{row['primary_category']}: "
            f"{row['total']} "
            f"(推荐 {row['recommended']})"
        )

    print("\n========== EXPLORATION ==========")

    count = conn.execute(
        """
        SELECT COUNT(*)
        FROM ai_analysis
        WHERE recommended = 0
          AND exploration_score >= 70
        """
    ).fetchone()[0]

    print("高探索价值非核心新闻:", count)

    foreign_errors = conn.execute(
        "PRAGMA foreign_key_check"
    ).fetchall()

    print("外键错误:", len(foreign_errors))

    print(
        "完整性检查:",
        conn.execute(
            "PRAGMA quick_check"
        ).fetchone()[0]
    )


# =========================
# 10. 命令行入口
# =========================

def main():

    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--input",
        type=Path,
        default=DEFAULT_INPUT
    )

    parser.add_argument(
        "--result",
        type=Path,
        default=DEFAULT_RESULT
    )

    parser.add_argument(
        "--commit",
        action="store_true",
        help="正式写入数据库"
    )

    args = parser.parse_args()

    if not DB_PATH.is_file():

        raise FileNotFoundError(DB_PATH)

    report, config_hash, records = prepare_import(
        args.input,
        args.result
    )

    # 默认只读检查，不修改数据库。
    with closing(sqlite3.connect(
        DB_PATH.resolve().as_uri() + "?mode=ro",
        uri=True,
        timeout=30
    )) as conn:

        conn.row_factory = sqlite3.Row

        article_count = verify_database_articles(
            conn,
            records
        )

    print("========== IMPORT CHECK ==========")
    print("Database:", DB_PATH)
    print("Model:", report["model"])
    print("Prompt:", report["prompt_version"])
    print("News groups:", len(records))
    print("Original articles:", article_count)
    print("Config hash:", config_hash)
    print("Task fingerprint:", report["fingerprint"])

    if not args.commit:

        print(
            "\n[Dry Run] 校验通过，未修改数据库"
        )

        return

    with closing(connect_db()) as conn:

        conn.executescript(SCHEMA)

        inserted, linked = import_results(
            conn,
            report,
            config_hash,
            records
        )

        print("\n========== IMPORT RESULT ==========")
        print("新增 AI 分析记录:", inserted)
        print("新增文章关联记录:", linked)

        print_statistics(conn)

    print("\n[OK] AI 数据库导入完成")


if __name__ == "__main__":

    try:

        main()

    except Exception as error:

        print(f"[Error] {error}", file=sys.stderr)

        sys.exit(1)
