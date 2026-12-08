import json
import logging
import time

log = logging.getLogger(__name__)

REQUEST_TIMEOUT_MS = 180_000
MAX_ATTEMPTS = 15
SUMMARY_BATCH = 10
SUMMARY_ATTEMPTS = 8   # 每批約 3 分鐘內放棄，5 批最差也在 workflow 30 分鐘逾時內


class Gemini:
    def __init__(self, api_key, models):
        from google import genai
        from google.genai import types

        self._client = genai.Client(
            api_key=api_key, http_options=types.HttpOptions(timeout=REQUEST_TIMEOUT_MS))
        self._types = types
        self.models = [models] if isinstance(models, str) else list(models)

    @property
    def model(self):
        return self.models[0]

    def ask_json(self, prompt, max_attempts=MAX_ATTEMPTS):
        config = self._types.GenerateContentConfig(
            response_mime_type="application/json", temperature=0.2)
        # 尖峰時段常見 503：忙碌的模型移到清單最後輪流試，最多約 10 分鐘
        for attempt in range(max_attempts):
            model = self.model
            try:
                resp = self._client.models.generate_content(
                    model=model, contents=prompt, config=config)
                return json.loads(resp.text)
            except Exception as exc:
                text = str(exc)
                self.models.pop(0)
                if "NOT_FOUND" in text or "limit: 0" in text:
                    log.warning("模型 %s 不能用，移除：%s", model, text[:80])
                else:
                    self.models.append(model)
                    log.warning("模型 %s 失敗：%s", model, text[:80])
                if not self.models or attempt == max_attempts - 1:
                    raise
                wait = 10 if attempt % len(self.models) != len(self.models) - 1 else 60
                time.sleep(wait)


SCORE_PROMPT = """你是我的新聞編輯。我的興趣：
{interests}

下面是今天的文章清單（JSON）。請依我的興趣替每一則打分數 0~10（10 = 非常想看），
並從這些分類選一個最合適的：{categories}；都不合適就填「其他」。
同一事件有多則報導時，只給資訊最完整的那則高分，其他給低分。

只回傳 JSON 陣列，格式：[{{"id": 數字, "score": 數字, "category": "分類"}}]

文章：
{articles}
"""

SUMMARY_PROMPT = """請替下面每篇文章寫繁體中文（台灣用語）的標題與摘要。
- title_zh：繁體中文標題；英文、日文、簡體中文都要翻成繁體中文，原本就是繁體中文的保留原意即可
- summary_zh：2~3 句重點摘要，不要加評論，數字保留
- brief_zh：一句話重點，25 字以內，給目錄用
- 公司、產品、人名沒有通用中文譯名的，保留原文（例如 Waveshare、M5Stack），不要自己音譯

只回傳 JSON 陣列，格式：[{{"id": 數字, "title_zh": "...", "summary_zh": "...", "brief_zh": "..."}}]

文章：
{articles}
"""


DEDUPE_PROMPT = """下面是今天候選的新聞（JSON）。找出「報導同一件事」的文章，
每組只保留資訊最完整的一則，其餘列為要移除。不同事件即使主題相近也不要移除。

只回傳 JSON：{{"remove": [要移除的 id]}}

文章：
{articles}
"""

HIGHLIGHT_PROMPT = """下面是今天晨報的文章（JSON）。挑出最重要的 5 件事，
每件寫一句繁體中文（台灣用語）重點，40 字以內，數字保留，不要加評論。
同一件事不要重複，盡量涵蓋不同分類。

只回傳 JSON 陣列，格式：[{{"id": 文章 id, "text": "重點"}}]

文章：
{articles}
"""


def dedupe_with_gemini(items, cfg, gemini):
    """評分是分批做的，跨批的同一事件要在這裡再併一次"""
    eligible = [i for i in items if i.score >= cfg["min_score"] and i.category in cfg["categories"]]
    candidates = sorted(eligible, key=lambda i: -i.score)[:cfg["max_articles"] * 2]
    if len(candidates) < 2:
        return
    articles = json.dumps(
        [{"id": i.id, "title": i.title, "summary": i.summary[:150]} for i in candidates], ensure_ascii=False)
    result = gemini.ask_json(DEDUPE_PROMPT.format(articles=articles))
    remove = {int(x) for x in result.get("remove", []) if str(x).isdigit()} if isinstance(result, dict) else set()
    removed = 0
    for item in candidates:
        if item.id in remove:
            item.score = -1
            removed += 1
    log.info("跨批去重：%d 則候選，移除 %d 則重複", len(candidates), removed)


def highlights_with_gemini(items, gemini):
    articles = json.dumps(
        [{"id": i.id, "category": i.category, "title": i.title_zh or i.title, "summary": i.summary_zh or i.summary[:200]}
         for i in items], ensure_ascii=False)
    by_id = {item.id: item for item in items}
    rows = gemini.ask_json(HIGHLIGHT_PROMPT.format(articles=articles), max_attempts=SUMMARY_ATTEMPTS)
    highlights = [(by_id[int(r["id"])], r["text"]) for r in rows
                  if str(r.get("id")).isdigit() and int(r["id"]) in by_id and r.get("text")][:5]
    log.info("今日重點 %d 則", len(highlights))
    return highlights


def score_with_gemini(items, cfg, gemini):
    batch_size = cfg["gemini"].get("batch_size", 80)
    by_id = {item.id: item for item in items}
    for start in range(0, len(items), batch_size):
        batch = items[start:start + batch_size]
        articles = json.dumps(
            [{"id": i.id, "source": i.source, "title": i.title, "summary": i.summary[:300]} for i in batch],
            ensure_ascii=False)
        prompt = SCORE_PROMPT.format(
            interests=cfg["interests"], categories="、".join(cfg["categories"]), articles=articles)
        for row in gemini.ask_json(prompt):
            item = by_id.get(row.get("id"))
            if item:
                item.score = int(row.get("score", 0))
                item.category = row.get("category") or item.feed_category
        log.info("Gemini 評分：%d/%d", min(start + batch_size, len(items)), len(items))
        time.sleep(4)  # 免費方案每分鐘請求數有限


def score_with_keywords(items, cfg):
    for item in items:
        text = f"{item.title} {item.summary}".lower()
        best, hits = item.feed_category, 0
        for category, words in cfg["keywords"].items():
            count = sum(1 for w in words if w.lower() in text)
            if count > hits:
                best, hits = category, count
        item.category = best
        item.score = min(10, 4 + hits * 2) if hits else 3


def select(items, cfg):
    order = {c: n for n, c in enumerate(cfg["categories"])}
    per_category = {}
    chosen = []
    for item in sorted(items, key=lambda i: (-i.score, -i.published.timestamp())):
        if item.score < cfg["min_score"] or item.category not in order:
            continue
        if per_category.get(item.category, 0) >= cfg["max_per_category"]:
            continue
        per_category[item.category] = per_category.get(item.category, 0) + 1
        chosen.append(item)
        if len(chosen) >= cfg["max_articles"]:
            break
    chosen.sort(key=lambda i: (order[i.category], -i.score))
    log.info("選出 %d 則：%s", len(chosen), per_category)
    return chosen


def summarize_with_gemini(items, gemini):
    from .collect import strip_html

    by_id = {item.id: item for item in items}
    done = 0
    # 分批送：單次請求小，塞車時比較容易成功；某批失敗不影響其他批
    for start in range(0, len(items), SUMMARY_BATCH):
        batch = items[start:start + SUMMARY_BATCH]
        articles = json.dumps(
            [{"id": i.id, "title": i.title, "text": (strip_html(i.body_html) or i.summary)[:1500]} for i in batch],
            ensure_ascii=False)
        try:
            rows = gemini.ask_json(SUMMARY_PROMPT.format(articles=articles), max_attempts=SUMMARY_ATTEMPTS)
        except Exception as exc:
            log.error("摘要第 %d～%d 篇失敗，略過：%s", start + 1, start + len(batch), str(exc)[:120])
            continue
        for row in rows:
            item = by_id.get(row.get("id"))
            if item:
                item.title_zh = row.get("title_zh", "")
                item.summary_zh = row.get("summary_zh", "")
                item.brief_zh = row.get("brief_zh", "")
                done += 1
    log.info("中文摘要 %d/%d 篇", done, len(items))
