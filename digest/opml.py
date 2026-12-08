import logging
from pathlib import Path

from lxml import etree

log = logging.getLogger(__name__)


def load_opml(path):
    path = Path(path)
    if not path.is_file():
        return []
    tree = etree.parse(str(path))
    feeds = []
    for outline in tree.iter("outline"):
        url = outline.get("xmlUrl")
        if not url:
            continue
        parent = outline.getparent()
        folder = parent.get("title") or parent.get("text") or "" if parent.tag == "outline" else ""
        feeds.append({"name": outline.get("title") or outline.get("text") or url,
                      "url": url, "category": folder})
    log.info("OPML %s：%d 個訂閱", path.name, len(feeds))
    return feeds


def merge_feeds(cfg_feeds, opml_feeds):
    seen = {f["url"] for f in cfg_feeds}
    return cfg_feeds + [f for f in opml_feeds if f["url"] not in seen]
