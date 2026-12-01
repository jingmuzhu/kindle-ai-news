
import sqlite3

from pathlib import Path


BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "news.db"

CATEGORIES = [
    "国内时政",
    "国际政治",
    "财经金融",
    "AI科技",
    "电力能源",
    "综合资讯"
]


def connect_readonly():

    conn = sqlite3.connect(
        DB_PATH.as_uri() + "?mode=ro",
        uri=True,
        timeout=10
    )

    conn.row_factory = sqlite3.Row

    return conn


def get_available_categories():

    conn = connect_readonly()

    try:

        rows = conn.execute("""
            SELECT DISTINCT category
            FROM articles
        """).fetchall()

        available = {
            row["category"] for row in rows
        }

        return [
            category
            for category in CATEGORIES
            if category in available
        ]

    finally:

        conn.close()


def get_latest_news(category, limit=5):

    conn = connect_readonly()

    try:

        sql = """
        SELECT
            id,
            title,
            source,
            category,
            language,
            url,
            published_at,
            first_seen,
            last_seen
        FROM articles
        WHERE category = ?
        ORDER BY
            published_at IS NULL ASC,
            datetime(published_at) DESC,
            datetime(first_seen) DESC,
            id DESC
        LIMIT ?
        """

        rows = conn.execute(
            sql,
            (category, limit)
        ).fetchall()

        return [dict(row) for row in rows]

    finally:

        conn.close()


def get_total_articles():

    conn = connect_readonly()

    try:

        row = conn.execute("""
            SELECT COUNT(*) AS total
            FROM articles
        """).fetchone()

        return row["total"]

    finally:

        conn.close()


if __name__ == "__main__":

    print(f"Total articles: {get_total_articles()}")

    for category in get_available_categories():

        print(f"\n========== {category} ==========")

        articles = get_latest_news(category)

        for i, article in enumerate(articles, 1):

            print(
                f"{i}. [{article['source']}] "
                f"{article['title']}"
            )

            print(
                "   发布时间:",
                article["published_at"] or "未知"
            )
