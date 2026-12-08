import calendar
import html
import logging
import os
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import feedparser
import requests

log = logging.getLogger(__name__)

USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) morning-digest/1.0"
PUBLIC_LOG = os.environ.get("DIGEST_PUBLIC_LOG") == "1"  # 公開的 Actions log 不印來源名稱與網址
TRACKING_PARAMS = re.compile(r"^(utm_|fbclid|gclid|ref$|source$)")


@dataclass
class Item:
    id: int
    source: str
    feed_category: str
    title: str
    url: str
    published: datetime
    summary: str
    score: int = 0
    category: str = ""
    title_zh: str = ""
    summary_zh: str = ""
    brief_zh: str = ""
    fulltext: bool = True   # 社群貼文（Threads）RSS 本身就是全文，不另外抓網頁
    body_html: str = ""
    images: list = field(default_factory=list)


def normalize_url(url):
    parts = urlsplit(url.strip())
    query = [(k, v) for k, v in parse_qsl(parts.query) if not TRACKING_PARAMS.match(k)]
    return urlunsplit((parts.scheme, parts.netloc.lower(), parts.path, urlencode(query), ""))


def strip_html(text):
    text = re.sub(r"<[^>]+>", " ", text or "")
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def entry_time(entry):
    for key in ("published_parsed", "updated_parsed"):
        value = entry.get(key)
        if value:
            return datetime.fromtimestamp(calendar.timegm(value), tz=timezone.utc)
    return None


def fetch_feed(feed):
    try:
        resp = requests.get(feed["url"], headers={"User-Agent": USER_AGENT}, timeout=20)
        resp.raise_for_status()
        return feed, feedparser.parse(resp.content).entries
    except Exception as exc:
        log.debug("抓不到 %s：%s", feed["name"], exc)
        return feed, None


def collect(cfg, seen_urls, now):
    hours = cfg["monday_hours"] if now.weekday() == 0 else cfg["hours"]
    since = now - timedelta(hours=hours)

    with ThreadPoolExecutor(max_workers=16) as pool:
        results = list(pool.map(fetch_feed, cfg["feeds"]))

    failed = [feed["name"] for feed, entries in results if entries is None]
    if failed and PUBLIC_LOG:
        log.warning("%d 個來源抓不到", len(failed))
    elif failed:
        log.warning("%d 個來源抓不到：%s", len(failed), "、".join(failed))

    items, urls, titles = [], set(), set()
    active = 0
    for feed, entries in results:
        entries = entries or []
        kept = 0
        for entry in entries:
            published = entry_time(entry)
            link = entry.get("link")
            if not link or not published or published < since:
                continue
            url = normalize_url(link)
            title = strip_html(entry.get("title", ""))
            title_key = title.lower()
            if url in seen_urls or url in urls or title_key in titles:
                continue
            urls.add(url)
            titles.add(title_key)
            items.append(Item(
                id=len(items),
                source=feed["name"],
                feed_category=feed.get("category", ""),
                title=title,
                url=url,
                published=published,
                summary=strip_html(entry.get("summary", ""))[:600 if feed.get("fulltext", True) else 2000],
                fulltext=feed.get("fulltext", True),
            ))
            kept += 1
        if kept:
            active += 1
            if not PUBLIC_LOG:
                log.info("%s：%d 則（共 %d）", feed["name"], kept, len(entries))
    log.info("收集 %d 則（%d 小時內，%d/%d 個來源有新文章）", len(items), hours, active, len(results))
    return items, results
