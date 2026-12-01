
import json
import time
import sys

from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import news

from database import (
    init_db,
    connect_db,
    save_articles,
    get_statistics,
    now_utc
)


BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "news_sources.json"


def load_config():

    return json.loads(
        CONFIG_PATH.read_text(encoding="utf-8")
    )



def fetch_one(source, limit):

    start = time.monotonic()

    articles = []
    error = None
    success = False

    try:

        if source["type"] == "rss":

            articles = news.fetch_rss(
                source["name"],
                source["url"],
                limit
            )

        elif source["type"] == "hackernews_api":

            articles = news.fetch_hackernews(
                source["name"],
                source["url"],
                limit
            )

        else:

            raise ValueError(
                f"Unsupported type: {source['type']}"
            )

        if not articles:
            raise ValueError("No articles returned")

        success = True

    except Exception as e:

        error = str(e)

    elapsed = time.monotonic() - start

    status = "OK" if success else "FAIL"

    print(
        f"[{status}] {source['name']}: "
        f"{len(articles)} articles, "
        f"{elapsed:.2f}s",
        flush=True
    )

    if error:
        print(f"    {error}", flush=True)

    return {
        "source": source,
        "articles": articles,
        "success": success,
        "error": error,
        "elapsed": elapsed,
        "checked_at": now_utc()
    }



def collect_once(config=None):

    if config is None:
        config = load_config()

    sources = [
        item
        for item in config["sources"]
        if item.get("enabled", True)
    ]

    # Reuse existing news.py fetcher settings.
    limit = int(config["articles_per_source"])

    if limit <= 0:
        raise ValueError(
            "articles_per_source must be positive"
        )

    start = time.monotonic()

    conn = connect_db()

    success_count = 0
    failure_count = 0
    fetched_count = 0
    inserted_count = 0

    try:

        cursor = conn.execute("""
            INSERT INTO collection_runs (
                started_at
            )
            VALUES (?)
        """, (now_utc(),))

        run_id = cursor.lastrowid

        conn.commit()

        print("\n" + "=" * 55)
        print(f"Collection run: {run_id}")
        print(f"Enabled sources: {len(sources)}")
        print("=" * 55)

        with ThreadPoolExecutor(
            max_workers=config["max_workers"]
        ) as pool:

            for result in pool.map(
                lambda source: fetch_one(source, limit),
                sources
            ):

                source = result["source"]
                articles = result["articles"]

                if result["success"]:

                    success_count += 1
                    fetched_count += len(articles)

                    inserted_count += save_articles(
                        conn,
                        articles,
                        source
                    )

                else:

                    failure_count += 1

                conn.execute("""
                    INSERT INTO source_checks (
                        run_id,
                        source,
                        checked_at,
                        success,
                        article_count,
                        elapsed,
                        error
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                """, (
                    run_id,
                    source["name"],
                    result["checked_at"],
                    int(result["success"]),
                    len(articles),
                    result["elapsed"],
                    result["error"]
                ))

                conn.commit()

        conn.execute("""
            UPDATE collection_runs
            SET finished_at = ?,
                success_sources = ?,
                failed_sources = ?,
                fetched_articles = ?,
                new_articles = ?
            WHERE id = ?
        """, (
            now_utc(),
            success_count,
            failure_count,
            fetched_count,
            inserted_count,
            run_id
        ))

        conn.commit()

    finally:

        conn.close()

    stats = get_statistics()

    print("\n========== COLLECTION SUMMARY ==========")

    print(f"Successful sources: {success_count}")
    print(f"Failed sources:     {failure_count}")
    print(f"Fetched articles:   {fetched_count}")
    print(f"New articles:       {inserted_count}")
    print(f"Database total:     {stats['total']}")
    print(f"Unknown dates:      {stats['missing_dates']}")
    print(f"Elapsed: {time.monotonic() - start:.2f}s")

    print("\n========== CATEGORY STATISTICS ==========")

    for item in stats["categories"]:

        print(
            f"{item['category']}: "
            f"{item['count']}"
        )
    return {
        "run_id": run_id,
        "success_sources": success_count,
        "failed_sources": failure_count,
        "fetched_articles": fetched_count,
        "new_articles": inserted_count
    }



def collect_forever(stop_event):
    print("[Collector] Automatic collection mode", flush=True)
    interval = 1800
    database_ready = False

    while not stop_event.is_set():
        start = time.monotonic()
        try:
            if not database_ready:
                init_db()
                database_ready = True
            config = load_config()
            interval = int(config["collection_interval"])
            collect_once(config)
        except Exception as e:
            print(f"[Collector] Collection error: {e}", flush=True)

        if stop_event.is_set():
            break
        delay = max(1, interval - (time.monotonic() - start))
        print(f"[Collector] Next run in {delay:.0f}s", flush=True)
        stop_event.wait(delay)


def main():
    if "--loop" in sys.argv:
        collect_forever(Event())
    else:
        init_db()
        collect_once()


if __name__ == "__main__":

    try:
        main()

    except KeyboardInterrupt:
        print("\n[Collector] Stopped.")
