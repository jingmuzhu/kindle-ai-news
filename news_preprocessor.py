
"""
Kindle AI News - 新闻数据预处理模块
Version: 1.0.0

功能：
1. 全量读取指定时间窗口内的新闻
2. URL 和标题标准化
3. 基于并查集的新闻精确去重
4. 保留全部原始新闻及来源
5. 输出统计信息和结构化 JSON

不调用大模型，不修改数据库。
"""

import argparse
import json
import unicodedata

from pathlib import Path
from contextlib import closing
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit, urlunsplit, unquote_plus

from news_reader import connect_readonly


VERSION = "1.0.0"

TRACKING_PARAMS = {
    "fbclid",
    "gclid",
    "dclid",
    "msclkid"
}


# =========================
# 1. 标题标准化
# =========================

def normalize_title(title):

    title = unicodedata.normalize(
        "NFKC", str(title or "")
    )

    title = " ".join(title.split())

    return title.casefold()


# =========================
# 2. URL 标准化
# =========================

def normalize_url(url):

    if not url:
        return None

    try:
        parts = urlsplit(str(url).strip())

        if (
            parts.scheme.lower() not in {"http", "https"}
            or not parts.hostname
            or parts.username is not None
        ):
            return None

        # 检查端口是否合法
        _ = parts.port

        query_parts = []

        for item in parts.query.split("&"):

            if not item:
                continue

            name = unquote_plus(
                item.split("=", 1)[0]
            ).casefold()

            # 删除明确属于追踪用途的参数
            if (
                name.startswith("utm_")
                or name in TRACKING_PARAMS
            ):
                continue

            query_parts.append(item)

        return urlunsplit((
            parts.scheme.lower(),
            parts.netloc.lower(),
            parts.path or "/",
            "&".join(query_parts),
            parts.fragment
        ))

    except ValueError:
        return None


# =========================
# 3. 全量新闻读取
# =========================

def load_articles(as_of, hours=24):

    start = as_of - timedelta(hours=hours)

    sql = """
        SELECT
            id,
            title,
            source,
            category AS source_category,
            language,
            url,
            published_at,
            first_seen,

            CASE
                WHEN julianday(published_at) IS NOT NULL
                THEN 'published_at'
                ELSE 'first_seen'
            END AS time_basis

        FROM articles

        WHERE
            COALESCE(
                julianday(published_at),
                julianday(first_seen)
            ) > julianday(?)

        AND
            COALESCE(
                julianday(published_at),
                julianday(first_seen)
            ) <= julianday(?)

        AND julianday(first_seen) <= julianday(?)

        ORDER BY
            COALESCE(
                julianday(published_at),
                julianday(first_seen)
            ) DESC,
            id DESC
    """

    with closing(connect_readonly()) as conn:

        rows = conn.execute(
            sql,
            (
                start.isoformat(),
                as_of.isoformat(),
                as_of.isoformat()
            )
        ).fetchall()

    return [dict(row) for row in rows]


# =========================
# 4. 并查集
# =========================

class UnionFind:

    def __init__(self, ids):

        self.parent = {
            article_id: article_id
            for article_id in ids
        }

    def find(self, x):

        while self.parent[x] != x:

            self.parent[x] = self.parent[
                self.parent[x]
            ]

            x = self.parent[x]

        return x

    def union(self, a, b):

        root_a = self.find(a)
        root_b = self.find(b)

        if root_a == root_b:
            return False

        # 使用较小的 ID 作为集合根节点
        if root_a < root_b:
            self.parent[root_b] = root_a
        else:
            self.parent[root_a] = root_b

        return True


# =========================
# 5. 根据指定字段执行归并
# =========================

def merge_by_key(articles, uf, key_function):

    seen = {}
    merged_count = 0

    for article in articles:

        key = key_function(article)

        if not key:
            continue

        article_id = article["id"]

        if key in seen:

            if uf.union(article_id, seen[key]):
                merged_count += 1

        else:
            seen[key] = article_id

    return merged_count


# =========================
# 6. 新闻预处理
# =========================

def preprocess(articles, title_dedup=True):

    valid_articles = []

    for article in articles:

        title_key = normalize_title(
            article["title"]
        )

        # 仅排除没有有效标题的记录
        if not title_key:
            continue

        valid_articles.append({
            **article,
            "normalized_title": title_key,
            "normalized_url": normalize_url(
                article["url"]
            )
        })

    uf = UnionFind(
        article["id"]
        for article in valid_articles
    )

    # 第一层：URL 精确去重
    url_merges = merge_by_key(
        valid_articles,
        uf,
        lambda a: a["normalized_url"]
    )

    # 第二层：标题精确去重
    title_merges = 0

    if title_dedup:

        title_merges = merge_by_key(
            valid_articles,
            uf,
            lambda a: a["normalized_title"]
        )

    # 根据并查集根节点构建新闻组
    grouped = {}

    for article in valid_articles:

        root = uf.find(article["id"])

        grouped.setdefault(
            root, []
        ).append(article)

    groups = []

    for root, members in grouped.items():

        # 优先选择有有效 URL、
        # 有真实发布时间的文章作为代表
        representative = max(
            members,
            key=lambda a: (
                bool(a["normalized_url"]),
                a["time_basis"] == "published_at"
            )
        )

        groups.append({
            "group_id": root,

            "representative_id":
                representative["id"],

            "title":
                representative["title"],

            "article_ids": [
                a["id"] for a in members
            ],

            "titles": list(dict.fromkeys(
                a["title"] for a in members
            )),

            "sources": sorted({
                a["source"] for a in members
            }),

            "source_categories": sorted({
                a["source_category"]
                for a in members
                if a["source_category"]
            }),

            "article_count": len(members),

            # 保存全部原始记录
            "articles": members
        })

    stats = {
        "raw_articles": len(articles),

        "valid_articles": len(valid_articles),

        "empty_titles_removed":
            len(articles) - len(valid_articles),

        "without_valid_url": sum(
            not a["normalized_url"]
            for a in valid_articles
        ),

        "using_first_seen": sum(
            a["time_basis"] == "first_seen"
            for a in valid_articles
        ),

        "url_merges": url_merges,

        "title_merges": title_merges,

        "unique_groups": len(groups),

        "duplicate_records":
            len(valid_articles) - len(groups),

        "duplicate_groups": sum(
            g["article_count"] > 1
            for g in groups
        ),

        "dedup_rate_percent": round(
            100 * (
                len(valid_articles) - len(groups)
            ) / max(1, len(valid_articles)),
            2
        )
    }

    # 完整性检查：去重不能造成原始 ID 丢失
    original_ids = {
        a["id"] for a in valid_articles
    }

    grouped_ids = [
        article_id
        for group in groups
        for article_id in group["article_ids"]
    ]

    if (
        set(grouped_ids) != original_ids
        or len(grouped_ids) != len(original_ids)
    ):
        raise RuntimeError(
            "新闻归并完整性校验失败"
        )

    return groups, stats


# =========================
# 7. 时间参数解析
# =========================

def parse_as_of(value):

    try:

        dt = datetime.fromisoformat(
            value.replace("Z", "+00:00")
        )

    except ValueError:

        raise argparse.ArgumentTypeError(
            "请输入 ISO 8601 格式时间"
        ) from None

    if dt.tzinfo is None:

        raise argparse.ArgumentTypeError(
            "时间必须包含时区，例如 +08:00"
        )

    return dt.astimezone(timezone.utc)


# =========================
# 8. 主程序
# =========================

def main():

    parser = argparse.ArgumentParser(
        description="Kindle 新闻全量预处理"
    )

    parser.add_argument(
        "--hours",
        type=int,
        default=24
    )

    parser.add_argument(
        "--as-of",
        type=parse_as_of
    )

    parser.add_argument(
        "--url-only",
        action="store_true",
        help="仅使用 URL 去重"
    )

    parser.add_argument(
        "--preview",
        type=int,
        default=5
    )

    parser.add_argument(
        "--output",
        type=Path,
        help="将完整结果保存到 JSON 文件"
    )

    args = parser.parse_args()

    if args.hours <= 0 or args.preview < 0:
        parser.error("时间窗口必须为正数，预览数不能为负")

    as_of = (
        args.as_of
        or datetime.now(timezone.utc)
    )

    articles = load_articles(
        as_of,
        args.hours
    )

    groups, stats = preprocess(
        articles,
        title_dedup=not args.url_only
    )

    report = {
        "version": VERSION,

        "as_of_utc": as_of.isoformat(),

        "window_start_utc": (
            as_of - timedelta(hours=args.hours)
        ).isoformat(),

        "window_hours": args.hours,

        "title_dedup": not args.url_only,

        "statistics": stats,

        "groups": groups
    }

    print("\n========== 预处理统计 ==========")

    print(json.dumps(
        stats,
        ensure_ascii=False,
        indent=2
    ))

    print("\n========== 重复新闻示例 ==========")

    duplicates = [
        g for g in groups
        if g["article_count"] > 1
    ]

    for group in duplicates[:args.preview]:

        print(f"\n标题: {group['title']}")
        print(f"新闻 ID: {group['article_ids']}")
        print(f"来源: {', '.join(group['sources'])}")
        print(f"归并记录数: {group['article_count']}")

    if args.output:

        if args.output.suffix.lower() != ".json":
            parser.error("输出文件必须为 .json 格式")

        args.output.write_text(
            json.dumps(
                report,
                ensure_ascii=False,
                indent=2
            ),
            encoding="utf-8"
        )

        print(f"\n结果已保存: {args.output.resolve()}")

    print("\n[OK] 原始新闻 ID 完整性校验通过")
    print("[OK] 未修改数据库")
    print("[OK] 未调用 DeepSeek API")


if __name__ == "__main__":

    main()
