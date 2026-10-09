import json
from types import SimpleNamespace
from contextlib import asynccontextmanager
import asyncio

import pytest

from app.services import fanqie_publisher as publisher
from app.services.fanqie_reader import FanqieReader, source_record
from app.services.fanqie_workbench import validate_outline


def test_sessions_are_encrypted_and_tamper_rejected(tmp_path, monkeypatch):
    monkeypatch.setattr(publisher, "DATA_DIR", tmp_path)
    state = {"cookies": [{"name": "sessionid", "value": "synthetic-private-cookie"}], "origins": []}
    encrypted = publisher.encrypt_session(state)
    assert "synthetic-private-cookie" not in encrypted
    assert publisher.decrypt_session(encrypted) == state
    with pytest.raises(publisher.PublisherError):
        publisher.decrypt_session(encrypted[:-5] + "wrong")


def test_remote_matching_requires_position_and_title():
    item = SimpleNamespace(title="雨夜来客", chapter_number=1)
    assert publisher.remote_matches({"title": "第1章 雨夜来客", "pos": 1}, item)
    assert not publisher.remote_matches({"title": "第1章 雨夜来客", "pos": 2}, item)
    assert not publisher.remote_matches({"title": "别人的故事", "pos": 1}, item)


@pytest.mark.asyncio
async def test_reader_normalizes_nested_results_and_deduplicates(monkeypatch):
    reader = object.__new__(FanqieReader)

    async def get(path, **params):
        assert "cookie" not in json.dumps(params).lower()
        if path == "/api/search":
            book = {"book_id": "123", "book_name": "雨夜", "abstract": "小镇谜案", "author": "作者"}
            return {"data": {"search_tabs": [{"data": [book, book]}]}}
        return {"data": {"comment": [{"comment_id": "8", "text": "节奏很棒", "digg_count": 2}, {"comment_id": "8", "text": "节奏很棒"}]}}

    monkeypatch.setattr(reader, "get", get)
    result = await reader.search("悬疑")
    assert len(result) == 1
    assert result[0]["url"] == "https://fanqienovel.com/page/123"
    assert "retrieved_at" in result[0]
    comments = await reader.comments("123")
    assert len(comments) == 1 and comments[0]["text"] == "节奏很棒"


def test_private_reader_url_is_blocked():
    from fastapi import HTTPException
    with pytest.raises(HTTPException):
        FanqieReader("http://127.0.0.1:8011")


def test_manual_material_has_provenance_and_preserves_allowed_size():
    item = source_record("作者笔记", "", "字" * 30000, "manual")
    assert len(item["text"]) == 30000
    assert item["kind"] == "manual" and item["retrieved_at"]


def test_plan_must_have_contiguous_unique_chapters():
    plan = {"premise": "这是一个有完整设定的故事总纲", "ending": "最终揭开谜底", "chapters": [
        {"number": 2, "title": "雨夜", "synopsis": "主角在雨夜发现一具尸体，引出案件"},
    ]}
    with pytest.raises(ValueError, match="连续"):
        validate_outline(plan, 1)


@pytest.mark.asyncio
@pytest.mark.parametrize("ai_selected,existing,confirmed", [(True, False, True), (False, False, False), (True, True, False)])
async def test_real_publish_adapter_orders_declaration_receipt_and_readback(monkeypatch, ai_selected, existing, confirmed):
    events = []
    remote = {"item_id": "9001", "title": "第1章 雨夜来客", "pos": 1, "display_status": 1}

    class Response:
        async def json(self):
            return {"code": 0, "data": {"item_id": "9001"}}

    class ResponseContext:
        async def __aenter__(self):
            self.value = asyncio.get_running_loop().create_future()
            self.value.set_result(Response())
            return self

        async def __aexit__(self, *args):
            pass

    class Page:
        async def goto(self, *args, **kwargs):
            events.append("editor")

        async def evaluate(self, script):
            return ai_selected

        def expect_response(self, *args, **kwargs):
            return ResponseContext()

    @asynccontextmanager
    async def author_page(_):
        yield Page()

    async def read_books(_):
        return [{"book_id": "123", "book_name": "测试小说"}]

    async def fetch_chapter_items(page, book_id):
        return ([remote] if existing or "receipt" in events else []), "", []

    async def ready(*args):
        pass

    async def fill(*args):
        events.append("fill")

    async def options(page, use_ai):
        assert use_ai is True
        events.append("declare_ai")

    async def submit(page):
        events.append("submit")

    async def on_receipt(value):
        assert value == "9001"
        events.append("receipt")

    up = SimpleNamespace(fetch_chapter_items=fetch_chapter_items, wait_for_editor_ready=ready, fill_chapter=fill,
                         _navigate_to_publish_settings=options, _submit_confirm_publish=submit,
                         NEW_CHAPTER_URL_TPL="https://fanqienovel.com/main/writer/{book_id}/publish/",
                         _DISPLAY_STATUS_TEXT={1: "审核中"})
    monkeypatch.setattr(publisher, "adapter", lambda: up)
    monkeypatch.setattr(publisher, "author_page", author_page)
    monkeypatch.setattr(publisher, "read_books", read_books)
    item = SimpleNamespace(chapter_number=1, title="雨夜来客", content="小说正文")
    client = publisher.FanqiePublisher("synthetic-encrypted-session", "123")
    if confirmed:
        result = await client.publish(item, on_receipt)
        assert result == {"remote_id": "9001", "remote_status": "审核中"}
        assert events == ["editor", "fill", "declare_ai", "submit", "receipt"]
    else:
        with pytest.raises(publisher.PublisherError):
            await client.publish(item, on_receipt)
        assert "submit" not in events
