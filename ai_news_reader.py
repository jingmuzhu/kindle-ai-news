
"""
Kindle AI News
AI 新闻精选与发布模块 V1.0.0

1. 读取当前候选新闻快照
2. 从 SQLite 获取 AI 分析结果
3. 完成个性化排序与探索性推荐
4. 原子发布 Kindle 新闻快照

本模块不调用 DeepSeek API。
"""

import argparse
import json
import sys

from pathlib import Path
from contextlib import closing
from datetime import datetime, timezone


BASE_DIR = Path(__file__).resolve().parent

DEFAULT_INPUT = BASE_DIR / "preprocessed_incremental.json"
OUTPUT = BASE_DIR / "ai_dashboard.json"

MODEL = "deepseek-flash"
BATCH_SIZE = 20

CATEGORIES = [
    "国内时政",
    "国际政治",
    "财经金融",
    "AI科技",
    "电力能源",
    "综合资讯"
]

EXPLORATION_CATEGORY = "可能感兴趣的内容"

PAGE_LIMIT = 12
EXPLORATION_LIMIT = 12
EXPLORATION_MIN_SCORE = 70
MAX_PER_TOPIC = 3


# =========================
# 1. 探索新闻主题识别
# =========================

TOPIC_KEYWORDS = {
    "心理与认知": [
        "心理", "认知", "神经", "大脑",
        "行为科学", "睡眠", "情绪"
    ],
    "医学健康": [
        "医学", "健康", "临床", "疾病",
        "药物", "癌症", "公共卫生"
    ],
    "历史文化": [
        "历史", "文化", "考古", "文明",
        "人类进化"
    ],
    "哲学思想": [
        "哲学", "伦理", "认识论", "思想"
    ],
    "法律治理": [
        "法律", "法治", "司法",
        "立法", "公共管理"
    ],
    "经济管理": [
        "经济", "金融", "管理", "组织",
        "商业", "创新政策"
    ],
    "自然科学": [
        "物理", "化学", "生物",
        "天文", "量子", "数学",
        "地质", "遗传", "生态"
    ],
    "工程技术": [
        "工程", "材料", "机械",
        "航天", "通信", "制造"
    ],
    "人工智能": [
        "人工智能", "大模型", "机器学习",
        "深度学习", "计算机", "智能体"
    ],
    "社会科学": [
        "社会", "人口", "教育",
        "社会学", "社会流动"
    ]
}


def detect_topic(article):

    text = " ".join(
        article["tags"]
    ).casefold()

    scores = {
        topic: sum(
            keyword.casefold() in text
            for keyword in keywords
        )
        for topic, keywords in TOPIC_KEYWORDS.items()
    }

    topic = max(scores, key=scores.get)

    if scores[topic] == 0:
        return "其他知识"

    return topic


# =========================
# 2. 新闻综合评分
# =========================

def calculate_score(article):

    return (
        0.55 * article["relevance_score"]
        + 0.45 * article["importance_score"]
    )


# =========================
# 3. 从 SQLite 读取分析结果
# =========================

def load_analyzed_news(input_path):

    from news_reader import connect_readonly

    from ai_database import (
        make_config_hash,
        get_cached_analysis,
        verify_database_articles
    )

    data = json.loads(
        Path(input_path).read_text(
            encoding="utf-8-sig"
        )
    )

    profile = json.loads(
        (BASE_DIR / "user_profile.json").read_text(
            encoding="utf-8-sig"
        )
    )

    config_hash = make_config_hash(
        model=MODEL,
        profile=profile,
        batch_size=BATCH_SIZE
    )

    groups = data["groups"]

    if not groups:
        raise ValueError("候选新闻集为空")

    if len({g["group_id"] for g in groups}) != len(groups):
        raise ValueError("候选新闻存在重复 group_id")

    articles = []
    missing = []

    with closing(connect_readonly()) as conn:

        # 固定本次 SQLite 读取快照
        conn.execute("BEGIN")

        verify_database_articles(
            conn,
            [{"group": group} for group in groups]
        )

        for group in groups:

            cached = get_cached_analysis(
                conn,
                group,
                config_hash
            )

            if cached is None:

                missing.append(group["group_id"])
                continue

            representative = next(
                a for a in group["articles"]
                if a["id"] == group["representative_id"]
            )

            article = {
                "id": representative["id"],
                "group_id": group["group_id"],
                "analysis_id": cached["id"],

                # Kindle 使用 AI 中文标题
                "title": cached["title_zh"],
                "original_title": representative["title"],

                "source": representative["source"],
                "sources": group["sources"],
                "url": representative["url"],
                "language": representative["language"],
                "published_at": representative["published_at"],
                "first_seen": representative["first_seen"],

                # 使用 AI 内容分类
                "category": cached["primary_category"],

                "importance_score": cached["importance_score"],
                "relevance_score": cached["relevance_score"],
                "exploration_score": cached["exploration_score"],

                "recommended": bool(cached["recommended"]),
                "confidence": cached["confidence"],

                "tags": json.loads(cached["tags_json"]),

                "reason": cached["reason"],
                "exploration_reason": cached["exploration_reason"]
            }

            article["score"] = calculate_score(article)
            article["topic"] = detect_topic(article)

            articles.append(article)

    print("候选新闻组:", len(groups))
    print("已分析新闻:", len(articles))
    print("未分析新闻:", len(missing))

    # 不发布尚未完成分析的新闻快照
    if missing:

        raise RuntimeError(
            f"仍有 {len(missing)} 组新闻未分析，"
            "请先运行 ai_pipeline.py --run"
        )

    return data, config_hash, articles


# =========================
# 4. 常规新闻精选
# =========================

def select_regular_news(articles):

    pages = {}
    selected_ids = set()

    for category in CATEGORIES:

        candidates = [
            article for article in articles

            if article["category"] == category

            and article["recommended"]

            and article["confidence"] != "low"
        ]

        candidates.sort(
            key=lambda a: (
                a["score"],
                a["importance_score"],
                a["published_at"] or ""
            ),
            reverse=True
        )

        selected = candidates[:PAGE_LIMIT]

        if selected:

            pages[category] = selected

            selected_ids.update(
                a["group_id"] for a in selected
            )

    return pages, selected_ids


# =========================
# 5. 探索性新闻精选
# =========================

def select_exploration_news(
    articles,
    selected_ids
):

    candidates = [
        article for article in articles

        if article["group_id"] not in selected_ids

        and article["exploration_score"]
            >= EXPLORATION_MIN_SCORE

        and article["confidence"] != "low"
    ]

    candidates.sort(
        key=lambda a: (
            a["exploration_score"],
            not a["recommended"],
            a["importance_score"]
        ),
        reverse=True
    )

    selected = []
    topic_counts = {}

    for article in candidates:

        topic = article["topic"]

        count = topic_counts.get(topic, 0)

        # 避免一个知识领域占据整个栏目
        if count >= MAX_PER_TOPIC:
            continue

        selected.append(article)
        topic_counts[topic] = count + 1

        if len(selected) >= EXPLORATION_LIMIT:
            break

    return selected


# =========================
# 6. 构建完整精选快照
# =========================

def build_dashboard(input_path):

    data, config_hash, articles = (
        load_analyzed_news(input_path)
    )
    from ai_events import deduplicate

    original_count = len(articles)

    articles, event_merges = deduplicate(articles)

    print("事件去重前:", original_count)
    print("合并重复新闻:", len(event_merges))
    print("事件去重后:", len(articles))

    pages, selected_ids = (
        select_regular_news(articles)
    )

    exploration = select_exploration_news(
        articles,
        selected_ids
    )

    if exploration:

        pages[EXPLORATION_CATEGORY] = exploration

    if not pages:
        raise ValueError("没有满足条件的精选新闻")

    displayed_ids = [
        article["group_id"]
        for news in pages.values()
        for article in news
    ]

    if len(displayed_ids) != len(set(displayed_ids)):
        raise ValueError("精选栏目存在重复新闻组")

    return {
        "version": "1.0.0",
        "as_of_utc": data["as_of_utc"],
        "generated_at": datetime.now(
            timezone.utc
        ).isoformat(),
        "window_hours": data["window_hours"],
        "config_hash": config_hash,
        "candidate_count": original_count,
        "event_filtered_count": len(articles),
        "event_duplicate_count": len(event_merges),
        "event_merges": event_merges,
        "selected_count": len(displayed_ids),
        "pages": pages
    }


# =========================
# 7. 原子发布
# =========================

def publish_dashboard(dashboard):

    temp = OUTPUT.with_suffix(".json.tmp")

    temp.write_text(
        json.dumps(
            dashboard,
            ensure_ascii=False,
            indent=2
        ),
        encoding="utf-8"
    )

    temp.replace(OUTPUT)

    print("\n[Published]", OUTPUT)


# =========================
# 8. 供图片渲染模块调用
# =========================

def load_dashboard():

    if not OUTPUT.is_file():

        raise FileNotFoundError(
            "尚未发布 AI 精选新闻，"
            "请运行 ai_news_reader.py --publish"
        )

    return json.loads(
        OUTPUT.read_text(encoding="utf-8")
    )


# =========================
# 9. 终端预览
# =========================

def print_dashboard(dashboard):

    print("\n========== AI DASHBOARD ==========")

    print("数据快照:", dashboard["as_of_utc"])
    print("候选数量:", dashboard["candidate_count"])
    print("精选数量:", dashboard["selected_count"])
    print("栏目数量:", len(dashboard["pages"]))

    for category, articles in dashboard["pages"].items():

        print(f"\n========== {category} ==========")

        for i, article in enumerate(articles, 1):

            print(f"{i}. {article['title']}")

            print(
                f"   来源: {article['source']}"
                f" | 综合评分: {article['score']:.1f}"
                f" | 探索评分: {article['exploration_score']}"
            )

            if category == EXPLORATION_CATEGORY:

                print(f"   主题: {article['topic']}")
                print(f"   {article['exploration_reason']}")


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
        "--publish",
        action="store_true"
    )

    args = parser.parse_args()

    dashboard = build_dashboard(args.input)

    print_dashboard(dashboard)

    if args.publish:

        publish_dashboard(dashboard)

    else:

        print("\n[Dry Run] 尚未发布新闻快照")


if __name__ == "__main__":

    try:
        main()

    except Exception as error:

        print(f"[Error] {error}", file=sys.stderr)

        sys.exit(1)
