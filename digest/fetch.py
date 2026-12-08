import hashlib
import html
import io
import logging
import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urljoin, urlsplit

import requests
import trafilatura
from lxml import etree, html as lxml_html
from PIL import Image

from .collect import PUBLIC_LOG, USER_AGENT

log = logging.getLogger(__name__)

HEADERS = {"User-Agent": USER_AGENT}
MIN_IMAGE_SIDE = 120


def convert_image(data, img_cfg):
    image = Image.open(io.BytesIO(data))
    if min(image.size) < MIN_IMAGE_SIDE:
        return None
    image = image.convert("L")
    image.thumbnail((img_cfg["max_width"], img_cfg["max_height"]))
    out = io.BytesIO()
    image.save(out, "JPEG", quality=img_cfg["jpeg_quality"], optimize=True)
    return out.getvalue()


def localize_images(item, root, img_cfg):
    for img in root.iter("img"):
        src = img.get("src") or img.get("data-src")
        data = None
        if src and len(item.images) < img_cfg["max_per_article"] * 2:
            try:
                resp = requests.get(urljoin(item.url, src), headers=HEADERS, timeout=20)
                resp.raise_for_status()
                data = convert_image(resp.content, img_cfg)
            except Exception as exc:
                log.debug("圖片失敗 %s：%s", src, exc)
        if data is None:
            img.drop_tree()
            continue
        name = f"images/{hashlib.sha1(src.encode()).hexdigest()[:16]}.jpg"
        item.images.append((name, data))
        for attr in list(img.attrib):
            if attr not in ("alt",):
                del img.attrib[attr]
        img.set("src", name)


def narrow_to_container(page_html, url, containers):
    host = urlsplit(url).netloc
    xpath = next((xp for suffix, xp in containers.items() if host.endswith(suffix)), None)
    if not xpath:
        return page_html
    found = lxml_html.fromstring(page_html).xpath(xpath)
    if not found:
        return page_html
    inner = "".join(etree.tostring(el, method="html", encoding="unicode") for el in found)
    return f"<html><body><article>{inner}</article></body></html>"


def fetch_article(item, img_cfg, containers):
    try:
        resp = requests.get(item.url, headers=HEADERS, timeout=25)
        resp.raise_for_status()
        page_html = narrow_to_container(resp.text, item.url, containers)
        extracted = trafilatura.extract(
            page_html, output_format="html", include_images=True,
            include_links=False, include_comments=False, url=item.url)
    except Exception as exc:
        log.warning("全文失敗 %s：%s", "（公開 log 隱藏網址）" if PUBLIC_LOG else item.url,
                    type(exc).__name__ if PUBLIC_LOG else exc)
        return
    if not extracted:
        return
    root = lxml_html.fromstring(extracted)
    body = root.find("body")
    if body is None:
        body = root
    for el in body.iter(tag=etree.Element):
        for attr in ("class", "style", "id"):
            el.attrib.pop(attr, None)
    localize_images(item, body, img_cfg)
    parts = []
    if body.text and body.text.strip():
        parts.append(f"<p>{html.escape(body.text.strip())}</p>")
    for child in body:
        parts.append(etree.tostring(child, method="xml", encoding="unicode"))
    item.body_html = "\n".join(parts)


def drop_shared_images(items, max_per_article):
    """同一張圖出現在多篇文章，多半是網站 logo 或廣告；去掉後每篇只留前幾張"""
    counts = Counter(name for item in items for name in {n for n, _ in item.images})
    shared = {name for name, c in counts.items() if c > 1}
    for item in items:
        keep, drop = [], set()
        for name, data in item.images:
            if name in shared or len(keep) >= max_per_article or any(name == k for k, _ in keep):
                drop.add(name)
            else:
                keep.append((name, data))
        drop -= {k for k, _ in keep}
        item.images = keep
        for name in drop:
            item.body_html = re.sub(rf'<img[^>]*src="{re.escape(name)}"[^>]*/>', "", item.body_html)


def fetch_all(items, img_cfg, containers=None):
    containers = containers or {}
    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(lambda i: fetch_article(i, img_cfg, containers), items))
    drop_shared_images(items, img_cfg["max_per_article"])
    ok = sum(1 for i in items if i.body_html)
    log.info("全文 %d/%d，圖片 %d 張", ok, len(items), sum(len(i.images) for i in items))
