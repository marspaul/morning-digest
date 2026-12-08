"""來源健康狀態：連續幾天抓不到就停用，每週重試一次，恢復了就自動加回"""
import json
import logging
from datetime import date

from .collect import PUBLIC_LOG

log = logging.getLogger(__name__)

DISABLE_AFTER_DAYS = 3   # 連續 3 天（含第一天）抓不到就停用
RETRY_EVERY_DAYS = 7


def load_health(path):
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def save_health(path, health):
    path.write_text(json.dumps(health, ensure_ascii=False, indent=1), encoding="utf-8")


def days_between(a, b):
    return (date.fromisoformat(b) - date.fromisoformat(a)).days


def active_feeds(feeds, health, today):
    active, skipped, retry = [], [], []
    for feed in feeds:
        entry = health.get(feed["url"])
        if entry and entry.get("disabled"):
            if days_between(entry["last_try"], today) < RETRY_EVERY_DAYS:
                skipped.append(feed)
                continue
            retry.append(feed)
        active.append(feed)
    if skipped or retry:
        log.info("停用中的失效來源 %d 個，今天重試 %d 個", len(skipped) + len(retry), len(retry))
    return active


def update_health(health, results, today):
    newly_disabled, recovered = [], []
    for feed, entries in results:
        url = feed["url"]
        if entries is not None:
            if health.pop(url, None):
                recovered.append(feed["name"])
            continue
        entry = health.setdefault(url, {"name": feed["name"], "first_fail": today})
        entry["last_try"] = today
        if not entry.get("disabled") and days_between(entry["first_fail"], today) >= DISABLE_AFTER_DAYS - 1:
            entry["disabled"] = True
            newly_disabled.append(feed["name"])
    for label, names in (("新停用", newly_disabled), ("恢復", recovered)):
        if names:
            log.info("%s %d 個來源%s", label, len(names), "" if PUBLIC_LOG else "：" + "、".join(names))
