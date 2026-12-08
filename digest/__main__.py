import argparse
import json
import logging
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

from .collect import collect
from .epub import build_epub
from .fetch import fetch_all
from .opml import load_opml, merge_feeds
from .health import active_feeds, load_health, save_health, update_health
from .rank import (Gemini, dedupe_with_gemini, highlights_with_gemini, score_with_gemini,
                   score_with_keywords, select, summarize_with_gemini)
from .collect import PUBLIC_LOG
from .upload import cleanup, pull_state, push_state, remote_has, upload

TAIPEI = timezone(timedelta(hours=8))
ROOT = Path(__file__).resolve().parent.parent
SEEN_KEEP_DAYS = 14

log = logging.getLogger("digest")


def load_secrets(path):
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"'))


def load_seen(path, now):
    if not path.is_file():
        return {}
    seen = json.loads(path.read_text(encoding="utf-8"))
    cutoff = (now - timedelta(days=SEEN_KEEP_DAYS)).isoformat()
    return {url: t for url, t in seen.items() if t >= cutoff}


def setup_logging(log_dir, date_text):
    log_dir.mkdir(exist_ok=True)
    handlers = [logging.StreamHandler(sys.stdout),
                logging.FileHandler(log_dir / f"{date_text}.log", encoding="utf-8")]
    logging.basicConfig(level=logging.INFO, handlers=handlers,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    level = logging.ERROR if PUBLIC_LOG else logging.WARNING
    for noisy in ("httpx", "httpx2", "google_genai", "trafilatura", "urllib3", "charset_normalizer"):
        logging.getLogger(noisy).setLevel(level)


def main():
    parser = argparse.ArgumentParser(prog="digest")
    parser.add_argument("--config", default=str(ROOT / "config.yaml"))
    parser.add_argument("--no-ai", action="store_true", help="不呼叫 Gemini，用關鍵字篩")
    parser.add_argument("--no-upload", action="store_true")
    parser.add_argument("--keep-seen", action="store_true", help="不記錄已讀，方便重跑測試")
    args = parser.parse_args()

    now = datetime.now(TAIPEI)
    date_text = now.strftime("%Y%m%d")
    setup_logging(ROOT / "logs", date_text)
    load_secrets(ROOT / "secrets.env")

    cfg = yaml.safe_load(Path(args.config).read_text(encoding="utf-8"))
    skip = set(cfg.get("opml_skip_folders") or [])
    opml_feeds = [f for f in load_opml(ROOT / cfg.get("opml", "feedly.opml")) if f["category"] not in skip]
    cfg["feeds"] = merge_feeds(cfg["feeds"], opml_feeds)
    excluded = cfg.get("exclude_feeds") or []
    cfg["feeds"] = [f for f in cfg["feeds"] if not any(x in f["url"] for x in excluded)]

    seen_path = ROOT / "state" / "seen.json"
    seen_path.parent.mkdir(exist_ok=True)
    state_remote = None if args.no_upload else cfg["upload"].get("state_remote")
    if state_remote:
        pull_state(state_remote, seen_path)
    seen = load_seen(seen_path, now)
    health_path = seen_path.parent / "feed-health.json"
    if state_remote:
        pull_state(state_remote, health_path)
    health = load_health(health_path)
    today = now.date().isoformat()
    cfg["feeds"] = active_feeds(cfg["feeds"], health, today)

    items, results = collect(cfg, seen, now)
    update_health(health, results, today)
    save_health(health_path, health)
    if state_remote:
        push_state(health_path, state_remote)
    if not items:
        log.warning("沒有新文章，結束")
        return 0

    api_key = os.environ.get(cfg["gemini"]["api_key_env"])
    gemini = summarizer = None
    if api_key and not args.no_ai:
        gemini = Gemini(api_key, cfg["gemini"]["score_model"])
        summarizer = Gemini(api_key, cfg["gemini"]["summary_model"])
    else:
        log.info("沒有 Gemini key 或指定 --no-ai，改用關鍵字篩選")

    if gemini:
        try:
            score_with_gemini(items, cfg, gemini)
        except Exception as exc:
            log.error("Gemini 評分失敗，改用關鍵字：%s", exc)
            gemini = None
            score_with_keywords(items, cfg)
    else:
        score_with_keywords(items, cfg)

    if gemini:
        try:
            dedupe_with_gemini(items, cfg, gemini)
        except Exception as exc:
            log.error("跨批去重失敗，略過：%s", str(exc)[:120])

    chosen = select(items, cfg)
    fetch_all(chosen, cfg["image"], cfg.get("site_containers"))

    if summarizer:
        try:
            summarize_with_gemini(chosen, summarizer)
        except Exception as exc:
            log.error("Gemini 摘要失敗，略過摘要：%s", exc)
    highlights = []
    if summarizer:
        try:
            highlights = highlights_with_gemini(chosen, summarizer)
        except Exception as exc:
            log.error("今日重點失敗，略過：%s", str(exc)[:120])

    out_dir = ROOT / cfg["output"]["dir"]
    out_dir.mkdir(exist_ok=True)
    out_path = out_dir / f"digest-{date_text}.epub"
    remotes = [] if args.no_upload else cfg["upload"].get("rclone_remotes") or []
    if out_path.exists() or any(remote_has(r, out_path.name) for r in remotes):
        out_path = out_dir / f"digest-{date_text}-{now.strftime('%H%M')}.epub"  # 同一天重跑不覆蓋
    build_epub(chosen, out_path, now.strftime("%Y-%m-%d"), TAIPEI, highlights)

    ok = True
    if not args.no_upload:
        ok = upload(out_path, cfg["upload"])
    cleanup(out_dir, cfg["output"]["keep_days"])

    if not args.keep_seen:
        stamp = now.isoformat()
        seen.update({item.url: stamp for item in items})
        seen_path.write_text(json.dumps(seen, ensure_ascii=False, indent=0), encoding="utf-8")
        if state_remote:
            ok = push_state(seen_path, state_remote) and ok
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
