import logging
import re
from html import escape
from itertools import groupby

from ebooklib import epub

log = logging.getLogger(__name__)

CSS = """
body { font-family: serif; line-height: 1.6; }
h1 { font-size: 1.4em; margin: 0.2em 0 0.4em; }
h2 { font-size: 1.15em; margin: 1em 0 0.3em; }
.meta { font-size: 0.8em; margin-bottom: 0.6em; }
.summary { border: 1px solid currentColor; border-left-width: 4px; padding: 0.3em 0.6em; margin: 0.6em 0 1em; }
.orig { font-size: 0.85em; font-style: italic; }
.link { font-size: 0.8em; word-break: break-all; }
img { max-width: 100%; height: auto; display: block; margin: 0.6em auto; }
table { border-collapse: collapse; width: 100%; margin: 0.6em 0; }
td, th { border: 1px solid currentColor; padding: 0.2em 0.4em; vertical-align: middle; }
td p, th p { margin: 0; }
td img { max-width: 8em; margin: 0.2em auto; }
ul.index { padding-left: 1.2em; }
ul.index li, ol.highlights li { margin-bottom: 0.5em; }
.brief { display: block; font-size: 0.85em; }
ol.highlights { padding-left: 1.4em; border-bottom: 1px solid currentColor; padding-bottom: 0.6em; }
"""


def local_time(dt, tz):
    return dt.astimezone(tz).strftime("%m/%d %H:%M")


def article_page(n, item, tz):
    title = item.title_zh or item.title
    orig = f'<p class="orig">{escape(item.title)}</p>' if item.title_zh and item.title_zh != item.title else ""
    summary = f'<div class="summary">{escape(item.summary_zh)}</div>' if item.summary_zh else ""
    note = "" if not item.fulltext else "<p>（無法取得全文，請開原文連結）</p>"
    body = item.body_html or f"<p>{escape(item.summary)}</p>{note}"
    page = epub.EpubHtml(title=title, file_name=f"a{n:02d}.xhtml", lang="zh-TW")
    page.content = f"""<html><head><title>{escape(title)}</title></head><body>
<h1>{escape(title)}</h1>
{orig}
<div class="meta">{escape(item.source)} · {escape(item.category)} · {local_time(item.published, tz)}</div>
{summary}
{body}
<p class="link">原文：<a href="{escape(item.url)}">{escape(item.url)}</a></p>
</body></html>"""
    return page


def brief_of(item):
    if item.brief_zh:
        return item.brief_zh
    first = re.split(r"(?<=[。！？])", item.summary_zh or "", maxsplit=1)[0]
    return first[:60]


def index_page(date_text, groups, pages, highlights):
    sections = []
    if highlights:
        rows = "".join(f'<li><a href="{pages[i.id].file_name}">{escape(text)}</a></li>' for i, text in highlights)
        sections.append(f'<h2>今日重點</h2><ol class="highlights">{rows}</ol>')
    for category, items in groups:
        rows = "".join(
            f'<li><a href="{pages[i.id].file_name}">{escape(i.title_zh or i.title)}</a>'
            + (f'<span class="brief">{escape(brief_of(i))}</span>' if brief_of(i) else "") + "</li>"
            for i in items)
        sections.append(f"<h2>{escape(category)}（{len(items)}）</h2><ul class=\"index\">{rows}</ul>")
    page = epub.EpubHtml(title="目錄", file_name="index.xhtml", lang="zh-TW")
    page.content = f"""<html><head><title>晨報 {date_text}</title></head><body>
<h1>晨報 {date_text}</h1>
{''.join(sections)}
</body></html>"""
    return page


def build_epub(items, path, date_text, tz, highlights=None):
    book = epub.EpubBook()
    book.set_identifier(f"morning-{path.stem}")  # 每個檔案不同 ID，Calibre 才不會把同一天的重跑當成同一本
    book.set_title(f"晨報 {date_text}")
    book.set_language("zh-TW")
    book.add_author("morning-digest")

    style = epub.EpubItem(uid="style", file_name="style.css", media_type="text/css", content=CSS)
    book.add_item(style)

    pages = {}
    for n, item in enumerate(items, 1):
        page = article_page(n, item, tz)
        page.add_item(style)
        pages[item.id] = page
        book.add_item(page)

    added = set()
    for item in items:
        for name, data in item.images:
            if name not in added:
                added.add(name)
                book.add_item(epub.EpubItem(uid=name.replace("/", "_"), file_name=name,
                                            media_type="image/jpeg", content=data))

    groups = [(c, list(g)) for c, g in groupby(items, key=lambda i: i.category)]
    index = index_page(date_text, groups, pages, highlights or [])
    index.add_item(style)
    book.add_item(index)

    book.toc = [epub.Link("index.xhtml", "目錄", "index")] + [
        (epub.Section(category), [pages[i.id] for i in group]) for category, group in groups]
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    book.spine = [index] + [pages[i.id] for i in items]
    epub.write_epub(str(path), book)
    log.info("EPUB：%s（%d 篇，%d 張圖）", path, len(items), len(added))
