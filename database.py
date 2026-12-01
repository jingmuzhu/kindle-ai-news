
import sqlite3
import hashlib

from pathlib import Path
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime


BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "news.db"


def now_utc():

    return datetime.now(timezone.utc).isoformat()


def connect_db():

    conn = sqlite3.connect(
        DB_PATH,
        timeout=30
    )

    conn.row_factory = sqlite3.Row

    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")

    return conn


def init_db():

    conn = connect_db()

    try:

        conn.executescript("""
        CREATE TABLE IF NOT EXISTS articles (
            id INTEGER PRIMARY KEY AUTOINCREMENT,

            article_key TEXT NOT NULL UNIQUE,

            source TEXT NOT NULL,
            category TEXT,
            language TEXT,

            title TEXT NOT NULL,
            url TEXT,

            published TEXT,
            published_at TEXT,

            first_seen TEXT NOT NULL,
            last_seen TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS collection_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,

            started_at TEXT NOT NULL,
            finished_at TEXT,

            success_sources INTEGER DEFAULT 0,
            failed_sources INTEGER DEFAULT 0,

            fetched_articles INTEGER DEFAULT 0,
            new_articles INTEGER DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS source_checks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,

            run_id INTEGER NOT NULL,
            source TEXT NOT NULL,

            checked_at TEXT NOT NULL,

            success INTEGER NOT NULL,
            article_count INTEGER DEFAULT 0,

            elapsed REAL,
            error TEXT,

            FOREIGN KEY(run_id)
                REFERENCES collection_runs(id)
        );

        CREATE INDEX IF NOT EXISTS idx_category
        ON articles(category);

        CREATE INDEX IF NOT EXISTS idx_source
        ON articles(source);

        CREATE INDEX IF NOT EXISTS idx_published
        ON articles(published_at);

        CREATE INDEX IF NOT EXISTS idx_first_seen
        ON articles(first_seen);

        CREATE INDEX IF NOT EXISTS idx_source_checks
        ON source_checks(source, checked_at);
        """)

        conn.commit()

    finally:

        conn.close()

    print(f"[Database] Ready: {DB_PATH}")


def normalize_published(value):

    if not value:
        return None

    value = str(value).strip()

    try:

        dt = datetime.fromisoformat(
            value.replace("Z", "+00:00")
        )

    except ValueError:

        try:
            dt = parsedate_to_datetime(value)
        except (ValueError, TypeError, OverflowError):
            return None

    # Do not guess an unknown timezone.
    if dt.tzinfo is None:
        return None

    return dt.astimezone(
        timezone.utc
    ).isoformat()


def make_article_key(article):

    source = article["source"]
    url = str(article.get("url") or "").strip()

    title = " ".join(
        article["title"].lower().split()
    )

    identity = url if url else title

    raw = f"{source}|{identity}"

    return hashlib.sha256(
        raw.encode("utf-8")
    ).hexdigest()


def save_articles(conn, articles, source_config):

    inserted = 0
    timestamp = now_utc()

    for article in articles:

        title = str(
            article.get("title") or ""
        ).strip()

        if not title:
            continue

        article = {
            **article,
            "source": source_config["name"],
            "title": title
        }

        key = make_article_key(article)

        cursor = conn.execute("""
            INSERT OR IGNORE INTO articles (
                article_key,
                source,
                category,
                language,
                title,
                url,
                published,
                published_at,
                first_seen,
                last_seen
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            key,
            article["source"],
            source_config["category"],
            source_config["language"],
            title,
            article.get("url", ""),
            article.get("published", ""),
            normalize_published(
                article.get("published")
            ),
            timestamp,
            timestamp
        ))

        inserted += cursor.rowcount

        conn.execute("""
            UPDATE articles
            SET last_seen = ?
            WHERE article_key = ?
        """, (timestamp, key))

    return inserted


def get_statistics():

    conn = connect_db()

    try:

        total = conn.execute("""
            SELECT COUNT(*) AS total
            FROM articles
        """).fetchone()["total"]

        categories = conn.execute("""
            SELECT category, COUNT(*) AS count
            FROM articles
            GROUP BY category
            ORDER BY count DESC
        """).fetchall()

        sources = conn.execute("""
            SELECT source, COUNT(*) AS count
            FROM articles
            GROUP BY source
            ORDER BY count DESC
        """).fetchall()

        missing_dates = conn.execute("""
            SELECT COUNT(*) AS count
            FROM articles
            WHERE published_at IS NULL
        """).fetchone()["count"]

        return {
            "total": total,
            "categories": [
                dict(row) for row in categories
            ],
            "sources": [
                dict(row) for row in sources
            ],
            "missing_dates": missing_dates
        }

    finally:

        conn.close()


if __name__ == "__main__":

    init_db()

    stats = get_statistics()

    print(f"Total articles: {stats['total']}")
    print(f"Unknown dates: {stats['missing_dates']}")

    for item in stats["categories"]:

        print(
            f"{item['category']}: "
            f"{item['count']}"
        )
