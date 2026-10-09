"""Read-only sources. No author credentials, no full-book mirroring."""
import hashlib
import json
from urllib.parse import urlparse
from xml.etree import ElementTree
from datetime import datetime, timezone

import httpx

from app.security import validate_public_http_url


def walk_dicts(value):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from walk_dicts(child)
    elif isinstance(value, list):
        for child in value:
            yield from walk_dicts(child)


def source_record(title, url, text, kind="reference"):
    return {
        "id": hashlib.sha256((url + title).encode()).hexdigest()[:20],
        "title": title[:300], "url": url, "text": text[:30000], "kind": kind,
        "selected": False, "reason": "", "retrieved_at": datetime.now(timezone.utc).isoformat(),
    }


class FanqieReader:
    def __init__(self, base_url):
        self.base_url = validate_public_http_url(base_url)

    async def get(self, path, **params):
        validate_public_http_url(self.base_url)
        async with httpx.AsyncClient(timeout=45, follow_redirects=False) as client:
            response = await client.get(self.base_url + path, params=params)
            response.raise_for_status()
            if len(response.content) > 4_000_000:
                raise ValueError("素材接口响应过大")
            value = response.json()
        if not isinstance(value, dict) or value.get("code") not in (0, 200):
            raise ValueError("素材接口未返回成功结果")
        data = value.get("data", {})
        if isinstance(data, dict) and data.get("code", 0) not in (0, 200):
            raise ValueError("素材接口内部请求失败")
        return data

    async def search(self, query):
        data = await self.get("/api/search", key=query, tab_type=3, offset=0)
        books = {}
        for obj in walk_dicts(data):
            book_id = str(obj.get("book_id", ""))
            name = obj.get("book_name") or obj.get("title")
            if book_id.isdigit() and name and book_id not in books:
                info = {k: obj[k] for k in ("book_name", "author", "abstract", "description", "category", "word_number") if k in obj}
                books[book_id] = source_record(str(name), f"https://fanqienovel.com/page/{book_id}", json.dumps(info, ensure_ascii=False), "comparable")
        return list(books.values())[:15]

    async def comments(self, book_id):
        data = await self.get("/api/comment", book_id=book_id, count=50, offset=0)
        comments = {}
        for obj in walk_dicts(data):
            if obj.get("comment_id") and obj.get("text"):
                cid = str(obj["comment_id"])
                comments[cid] = {"id": cid, "text": str(obj["text"])[:3000], "likes": obj.get("digg_count", 0), "item_id": obj.get("item_id")}
        return list(comments.values())[:50]


async def background_search(query):
    """Sourced encyclopedia extracts, falling back to public web-search snippets."""
    async with httpx.AsyncClient(timeout=30, follow_redirects=False) as client:
        try:
            r = await client.get("https://zh.wikipedia.org/w/api.php", params={
                "action": "query", "generator": "search", "gsrsearch": query,
                "gsrlimit": 5, "prop": "extracts", "exintro": 1, "explaintext": 1,
                "exchars": 3000, "format": "json", "origin": "*",
            }, headers={"User-Agent": "FanqieWorkbench/0.1 (novel background research)"})
            r.raise_for_status()
            data = r.json()
            records = [source_record(p["title"], f"https://zh.wikipedia.org/?curid={p['pageid']}", p.get("extract", ""), "background")
                       for p in data.get("query", {}).get("pages", {}).values() if p.get("extract")]
            if records:
                return records
        except (httpx.HTTPError, ValueError, KeyError):
            pass
        r = await client.get("https://www.bing.com/search", params={"q": query, "format": "rss", "mkt": "zh-CN", "setlang": "zh-CN"})
        r.raise_for_status()
        if len(r.content) > 1_000_000:
            raise ValueError("背景检索响应过大")
        tree = ElementTree.fromstring(r.content)
    result = []
    for item in tree.findall("./channel/item")[:5]:
        title, url, snippet = item.findtext("title", ""), item.findtext("link", ""), item.findtext("description", "")
        if title and snippet and urlparse(url).scheme in ("https", "http"):
            result.append(source_record(title, url, "检索摘要（未阅读全文）：" + snippet, "background"))
    return result
