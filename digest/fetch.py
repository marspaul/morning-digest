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


RELATED_MARKERS = ("延伸報導", "延伸閱讀", "相關新聞", "相關文章", "相關報導", "推薦閱讀", "更多報導",
                   "看更多", "Related", "Read more", "Read More", "You may also like", "More from")
BLOCK_BARS = re.compile("[▁-█]")   # ▂ 這類方塊字元在部分字型顯示成亂碼，網站拿來表示「持平」


def normalized(text):
    return re.sub(r"\s+", "", text or "")


def clean_body(body, title):
    """拿掉重複的標題、文末的延伸閱讀，和顯示不出來的方塊字元"""
    for heading in body.iter("h1", "h2"):
        if normalized(heading.text_content()) == normalized(title):
            heading.drop_tree()
        break
    for el in list(body.iter("h2", "h3", "h4", "h5", "h6", "p", "div")):
        text = el.text_content().strip()
        if len(text) <= 12 and any(text.startswith(m) for m in RELATED_MARKERS):
            # 從標記往上每一層都刪掉「後面的兄弟」，前面的內文不動
            node = el
            while node is not body and node.getparent() is not None:
                for sibling in list(node.itersiblings()):
                    sibling.drop_tree()
                parent = node.getparent()
                if node is el:
                    node.drop_tree()
                node = parent
            break
    # 「延伸閱讀：某篇標題」這種單行推薦
    for el in list(body.iter("li", "p")):
        text = el.text_content().strip()
        if any(text.startswith(m + "：") or text.startswith(m + ":") for m in RELATED_MARKERS):
            parent = el.getparent()
            el.drop_tree()
            if parent is not None and parent.tag in ("ul", "ol") and len(parent) == 0:
                parent.drop_tree()
    for el in body.iter(tag=etree.Element):
        if el.text:
            el.text = BLOCK_BARS.sub("－", el.text)
        if el.tail:
            el.tail = BLOCK_BARS.sub("－", el.tail)


def cell_text(cell):
    texts = [t.strip() for t in cell.xpath(".//text()[not(ancestor::script) and not(ancestor::style)]")]
    return " ".join(t for t in texts if t)


def simple_table(orig):
    """原網頁表格 → 每格只留文字和第一張圖，避免巢狀 div 被擷取器丟掉"""
    table = etree.Element("table")
    for row in orig.iter("tr"):
        tr = etree.SubElement(table, "tr")
        for cell in row:
            if cell.tag not in ("td", "th"):
                continue
            td = etree.SubElement(tr, cell.tag)
            img = next(iter(cell.iter("img")), None)
            if img is not None and (img.get("src") or img.get("data-src")):
                etree.SubElement(td, "img", src=img.get("data-src") or img.get("src"))
            text = cell_text(cell)
            if text:
                p = etree.SubElement(td, "p")
                p.text = text
    return table


def rebuild_tables(body, page_html):
    tables = body.findall(".//table")
    if not tables:
        return
    originals = lxml_html.fromstring(page_html).xpath("//table[not(ancestor::table)]")
    used = set()

    def header(tb):
        row = next(iter(tb.iter("tr")), None)
        return normalized(cell_text(row)) if row is not None else ""

    for table in tables:
        first = header(table)
        for n, orig in enumerate(originals):
            if n not in used and first and header(orig) == first:
                used.add(n)
                table.getparent().replace(table, simple_table(orig))
                break


BLOCK_PAGE_MARKERS = ("安全检测", "安全檢測", "Just a moment", "Checking your browser",
                      "enable JavaScript", "Enable JavaScript", "verify you are human", "Access denied")


def is_block_page(extracted):
    text = lxml_html.fromstring(extracted).text_content()
    return len(text) < 400 and any(m in text for m in BLOCK_PAGE_MARKERS)


def fetch_article(item, img_cfg, containers):
    try:
        resp = requests.get(item.url, headers=HEADERS, timeout=25)
        resp.raise_for_status()
        if (resp.encoding or "").lower() in ("", "iso-8859-1"):
            resp.encoding = resp.apparent_encoding   # 沒標編碼時 requests 會當 latin-1，中文變亂碼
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
    if is_block_page(extracted):
        log.warning("全文被網站擋下（驗證頁），改用 RSS 摘要")
        return
    root = lxml_html.fromstring(extracted)
    body = root.find("body")
    if body is None:
        body = root
    for el in body.iter(tag=etree.Element):
        for attr in ("class", "style", "id"):
            el.attrib.pop(attr, None)
    rebuild_tables(body, page_html)
    clean_body(body, item.title)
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
