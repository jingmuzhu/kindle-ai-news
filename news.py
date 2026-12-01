
"""
Kindle AI News - 新闻采集底层模块
Version: 2.0.0

职责：
1. HTTP 网络请求与重试
2. RSS / Atom 数据解析
3. Hacker News API 数据获取

本模块不管理新闻源配置，
不负责数据库写入，
不负责定时调度，
不使用全局新闻采集数量配置。
"""

import html
import requests
import feedparser

from datetime import datetime, timezone
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


HEADERS = {
    "User-Agent": "KindleDashboard/2.0",
    "Accept": "*/*"
}


# =========================
# 1. HTTP 请求
# =========================

def get(url):

    retry = Retry(
        total=1,
        backoff_factor=1,
        status_forcelist=[
            429, 500, 502, 503, 504
        ],
        allowed_methods=["GET"]
    )

    with requests.Session() as session:

        adapter = HTTPAdapter(
            max_retries=retry
        )

        session.mount("http://", adapter)
        session.mount("https://", adapter)

        response = session.get(
            url,
            headers=HEADERS,
            timeout=(5, 10)
        )

        response.raise_for_status()

        return response


# =========================
# 2. RSS 新闻采集
# =========================

def fetch_rss(source, url, limit):

    response = get(url)

    feed = feedparser.parse(
        response.content
    )

    if not feed.entries:

        raise ValueError(
            f"No RSS entries. "
            f"Content-Type: "
            f"{response.headers.get('Content-Type')}"
        )

    articles = []

    for entry in feed.entries:

        title = html.unescape(
            entry.get("title", "")
        ).strip()

        if not title:
            continue

        articles.append({
            "source": source,

            "title": title,

            "url": entry.get("link", ""),

            "published": (
                entry.get("published")
                or entry.get("updated")
                or ""
            )
        })

        if len(articles) >= limit:
            break

    return articles


# =========================
# 3. Hacker News API
# =========================

def fetch_hackernews(source, api_url, limit):

    api_url = api_url.rstrip("/")

    ids = get(
        f"{api_url}/topstories.json"
    ).json()

    articles = []

    for story_id in ids[:limit]:

        try:

            item = get(
                f"{api_url}/item/{story_id}.json"
            ).json()

            if not item:
                continue

            if item.get("dead") or item.get("deleted"):
                continue

            title = html.unescape(
                item.get("title", "")
            ).strip()

            if not title:
                continue

            timestamp = item.get("time")

            published = (
                datetime.fromtimestamp(
                    timestamp,
                    tz=timezone.utc
                ).isoformat()
                if timestamp is not None
                else ""
            )

            articles.append({
                "source": source,

                "title": title,

                "url": item.get("url")
                or (
                    "https://news.ycombinator.com/"
                    f"item?id={story_id}"
                ),

                "published": published
            })

        except Exception as e:

            print(
                f"[HN item] {story_id}: {e}",
                flush=True
            )

    if not articles:

        raise ValueError(
            "No Hacker News articles"
        )

    return articles
