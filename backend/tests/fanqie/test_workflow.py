import json
import asyncio

import httpx
import pytest
from sqlalchemy import select

from app.api import fanqie as api
from app.models.chapter import Chapter
from app.models.fanqie import FanqieConnection, FanqieQueueItem, FanqieWorkbench
from app.services import fanqie_workbench as work
from app.services.fanqie_publisher import PublisherError

ROOT = "/api/fanqie/projects/owned"
pytestmark = pytest.mark.asyncio


class FakeAI:
    calls = []

    async def generate_text(self, **kwargs):
        self.calls.append(kwargs)
        return {"content": json.dumps({"content": "雨下了一整夜，验尸学徒打开了那本旧账册。" * 60, "summary": "学徒通过账册找到关键证据，解开本章冲突。", "continuity": "学徒已拿到账册，师父仍有秘密，雨夜之后是清晨。"}, ensure_ascii=False)}


async def fake_ai(db, user_id):
    return FakeAI()


async def start(client, monkeypatch, mode="generate"):
    monkeypatch.setattr(api, "get_ai", fake_ai)
    state = (await client.get(ROOT)).json()
    return await client.post(ROOT + "/run", json={"revision": state["revision"], "mode": mode, "authorize_submission": mode == "submit"})


async def test_permissions_and_revision(client):
    assert (await client.get("/api/fanqie/projects/foreign")).status_code == 404
    assert (await client.get(ROOT, headers={"x-test-user": ""})).status_code == 401
    assert (await client.post(ROOT + "/outline/confirm", json={"revision": 22})).status_code == 409


async def test_confirmation_and_explicit_submission_required(client, factory, monkeypatch):
    monkeypatch.setattr(api, "get_ai", fake_ai)
    async with factory() as db:
        row = await db.get(FanqieWorkbench, "owned")
        row.state = {**row.state, "confirmed_hash": "old-outline"}
        await db.commit()
    assert (await start(client, monkeypatch)).status_code == 409
    assert (await client.post(ROOT + "/outline/confirm", json={"revision": 0})).status_code == 200
    r = await client.post(ROOT + "/run", json={"revision": 1, "mode": "submit"})
    assert r.status_code == 400 and "勾选" in r.json()["detail"]
    assert (await start(client, monkeypatch, "submit")).status_code == 400


async def test_generate_restart_resume_without_duplicate_chapters(client, factory, monkeypatch):
    FakeAI.calls.clear()
    assert (await start(client, monkeypatch)).status_code == 200
    await work.process_next("owned", factory, ai_factory=fake_ai)
    first = (await client.get(ROOT)).json()
    assert first["queue"][0]["status"] == "ready"
    assert (await client.post(ROOT + "/pause")).status_code == 200
    await work.process_next("owned", factory, ai_factory=fake_ai)
    assert len(FakeAI.calls) == 1
    assert (await start(client, monkeypatch)).status_code == 200
    await work.process_next("owned", factory, ai_factory=fake_ai)
    await work.process_next("owned", factory, ai_factory=fake_ai)
    done = (await client.get(ROOT)).json()
    assert done["run_status"] == "completed"
    assert len(FakeAI.calls) == 2
    assert all(c["auto_mcp"] is False and c["handle_tool_calls"] is False for c in FakeAI.calls)
    assert "学徒已拿到账册" in FakeAI.calls[-1]["prompt"]
    assert (await start(client, monkeypatch)).status_code == 200
    await work.process_next("owned", factory, ai_factory=fake_ai)
    async with factory() as db:
        chapters = (await db.execute(select(Chapter))).scalars().all()
        assert len(chapters) == 2


async def test_truncated_generation_is_retried_but_never_saved(client, factory, monkeypatch):
    class Truncated:
        async def generate_text(self, **kwargs):
            return {"content": "half a chapter", "finish_reason": "length"}

    async def bad_ai(db, user_id):
        return Truncated()

    await start(client, monkeypatch)
    for _ in range(3):
        await work.process_next("owned", factory, ai_factory=bad_ai)
    state = (await client.get(ROOT)).json()
    assert state["run_status"] == "paused"
    assert state["queue"][0]["status"] == "failed"
    assert state["queue"][0]["words"] == 0
    assert state["queue"][1]["status"] == "pending"


async def test_bounded_batch_publishes_only_reviewed_chapters_then_resumes(client, factory, monkeypatch):
    FakeAI.calls.clear()
    monkeypatch.setattr(api, "get_ai", fake_ai)
    assert (await client.post(ROOT + "/run", json={"revision": 0, "through_chapter": 3})).status_code == 400
    assert (await client.post(ROOT + "/run", json={"revision": 0, "through_chapter": 1})).status_code == 200
    await work.process_next("owned", factory, ai_factory=fake_ai)
    await work.process_next("owned", factory, ai_factory=fake_ai)
    state = (await client.get(ROOT)).json()
    assert state["run_status"] == "completed"
    assert [q["status"] for q in state["queue"]] == ["ready", "pending"]
    assert len(FakeAI.calls) == 1
    async with factory() as db:
        row = await db.get(FanqieWorkbench, "owned")
        row.state = {**row.state, "config": {**row.state["config"], "book_id": "123"}}
        db.add(FanqieConnection(user_id="alice", encrypted_session="synthetic"))
        await db.commit()

    class Publisher:
        calls = []

        def __init__(self, session, book_id):
            assert book_id == "123"

        async def publish(self, item, on_receipt):
            self.calls.append(item.chapter_number)
            await on_receipt("987")
            return {"remote_id": "987", "remote_status": "审核中"}

    async def no_wait(_):
        pass

    monkeypatch.setattr(work.asyncio, "sleep", no_wait)
    state = (await client.get(ROOT)).json()
    assert (await client.post(ROOT + "/run", json={"revision": state["revision"], "mode": "submit", "authorize_submission": True, "through_chapter": 1})).status_code == 200
    await work.process_next("owned", factory, ai_factory=fake_ai, publisher_factory=Publisher)
    await work.process_next("owned", factory, ai_factory=fake_ai, publisher_factory=Publisher)
    state = (await client.get(ROOT)).json()
    assert state["run_status"] == "completed" and Publisher.calls == [1]
    assert [q["status"] for q in state["queue"]] == ["submitted", "pending"]
    assert len(FakeAI.calls) == 1
    assert (await client.post(ROOT + "/run", json={"revision": state["revision"], "through_chapter": 2})).status_code == 200
    await work.process_next("owned", factory, ai_factory=fake_ai)
    await work.process_next("owned", factory, ai_factory=fake_ai)
    assert len(FakeAI.calls) == 2
    assert (await client.get(ROOT)).json()["run_status"] == "completed"


@pytest.mark.parametrize("status", [401, 403])
async def test_provider_auth_failure_is_actionable_and_pauses_without_retry(client, factory, monkeypatch, status):
    class RejectedAI:
        calls = 0

        async def generate_text(self, **kwargs):
            self.calls += 1
            request = httpx.Request("POST", "https://provider.test/v1/chat/completions")
            response = httpx.Response(status, request=request, json={"error": "private-upstream-body"})
            raise httpx.HTTPStatusError("private-exception-detail", request=request, response=response)

    rejected = RejectedAI()

    async def rejected_ai(db, user_id):
        return rejected

    monkeypatch.setattr(api, "get_ai", rejected_ai)
    response = await client.post(ROOT + "/discuss", json={"revision": 0, "message": "讨论测试"})
    assert response.status_code == 502
    assert f"HTTP {status}" in response.json()["detail"] and "API Key" in response.json()["detail"]
    assert "private" not in response.text
    assert (await client.get(ROOT)).json()["state"]["messages"] == []

    await start(client, monkeypatch)
    rejected.calls = 0
    await work.process_next("owned", factory, ai_factory=rejected_ai)
    await work.process_next("owned", factory, ai_factory=rejected_ai)
    state = (await client.get(ROOT)).json()
    assert rejected.calls == 1
    assert state["run_status"] == "paused" and state["queue"][0]["status"] == "failed"
    assert state["queue"][0]["attempts"] == 1 and state["queue"][0]["words"] == 0
    assert f"HTTP {status}" in state["error"] and "private" not in state["error"]
    assert state["queue"][1]["status"] == "pending"


async def test_uncertain_submission_is_not_repeated(client, factory, monkeypatch):
    await start(client, monkeypatch)
    await work.process_next("owned", factory, ai_factory=fake_ai)
    async with factory() as db:
        row = await db.get(FanqieWorkbench, "owned")
        row.mode = "submit"
        row.state = {**row.state, "config": {**row.state["config"], "book_id": "123"}}
        db.add(FanqieConnection(user_id="alice", encrypted_session="synthetic-session"))
        await db.commit()

    class TimeoutPublisher:
        calls = 0

        def __init__(self, session, book_id):
            assert book_id == "123"

        async def publish(self, item, on_receipt):
            self.__class__.calls += 1
            await on_receipt("987")
            raise PublisherError("提交回执已收到，列表读取超时")

    await work.process_next("owned", factory, publisher_factory=TimeoutPublisher)
    await work.process_next("owned", factory, publisher_factory=TimeoutPublisher)
    state = (await client.get(ROOT)).json()
    item = state["queue"][0]
    assert TimeoutPublisher.calls == 1
    assert item["status"] == "uncertain" and item["remote_id"] == "987"
    assert (await start(client, monkeypatch, "submit")).status_code == 409

    class Readback:
        def __init__(self, *args):
            pass

        async def inspect(self, item):
            return [{"remote_id": "987", "remote_status": "审核中"}]

    monkeypatch.setattr(api, "FanqiePublisher", Readback)
    result = await client.post(f"{ROOT}/queue/{item['id']}/reconcile", json={})
    assert result.json()["resolved"] is True
    state = (await client.get(ROOT)).json()
    assert state["queue"][0]["status"] == "submitted"
    assert state["queue"][0]["remote_status"] == "审核中"


async def test_unknown_attempt_requires_manual_confirmation(client, factory, monkeypatch):
    await start(client, monkeypatch)
    async with factory() as db:
        row = await db.get(FanqieWorkbench, "owned")
        row.run_status = "paused"
        row.state = {**row.state, "config": {**row.state["config"], "book_id": "123"}}
        item = (await db.execute(select(FanqieQueueItem).order_by(FanqieQueueItem.chapter_number))).scalars().first()
        item.status = "uncertain"
        item_id = item.id
        db.add(FanqieConnection(user_id="alice", encrypted_session="synthetic"))
        await db.commit()

    class EmptyReadback:
        def __init__(self, *args):
            pass

        async def inspect(self, item):
            return []

    monkeypatch.setattr(api, "FanqiePublisher", EmptyReadback)
    url = f"{ROOT}/queue/{item_id}/reconcile"
    assert (await client.post(url, json={})).json()["resolved"] is False
    assert (await client.post(url, json={"confirmed_absent": True})).json()["resolved"] is True


async def test_publication_quota_pauses_with_correct_reason_without_retry(client, factory, monkeypatch):
    await start(client, monkeypatch)
    await work.process_next("owned", factory, ai_factory=fake_ai)
    async with factory() as db:
        row = await db.get(FanqieWorkbench, "owned")
        row.mode = "submit"
        row.state = {**row.state, "config": {**row.state["config"], "book_id": "123"}}
        db.add(FanqieConnection(user_id="alice", encrypted_session="synthetic"))
        await db.commit()

    class DailyLimitReached(RuntimeError):
        pass

    class LimitedPublisher:
        calls = 0

        def __init__(self, *args):
            pass

        async def publish(self, item, on_receipt):
            self.__class__.calls += 1
            raise DailyLimitReached("untrusted upstream error details")

    await work.process_next("owned", factory, publisher_factory=LimitedPublisher)
    await work.process_next("owned", factory, publisher_factory=LimitedPublisher)
    state = (await client.get(ROOT)).json()
    assert LimitedPublisher.calls == 1 and state["run_status"] == "paused"
    assert "发布额度上限" in state["error"] and "模型配置" not in state["error"]
    assert "untrusted" not in state["error"]
    assert state["queue"][0]["status"] == "uncertain"
    assert state["queue"][1]["status"] == "pending"


async def test_queued_plan_cannot_change_and_preview_is_private(client, monkeypatch):
    await start(client, monkeypatch)
    data = (await client.get(ROOT)).json()
    plan = data["state"]["outline"]
    assert (await client.post(ROOT + "/pause")).status_code == 200
    latest = (await client.get(ROOT)).json()
    r = await client.put(ROOT + "/outline", json={**plan, "revision": latest["revision"]})
    assert r.status_code == 409
    item_id = data["queue"][0]["id"]
    assert (await client.get(f"/api/fanqie/projects/foreign/queue/{item_id}")).status_code == 404


async def test_conflicting_existing_chapter_is_not_overwritten(client, factory, monkeypatch):
    async with factory() as db:
        db.add(Chapter(project_id="owned", chapter_number=1, title="用户原稿", content="保留此文本"))
        await db.commit()
    assert (await start(client, monkeypatch)).status_code == 409
    async with factory() as db:
        assert (await db.execute(select(Chapter.content))).scalar_one() == "保留此文本"
        assert not (await db.execute(select(FanqieQueueItem))).first()


async def test_restart_recovers_generation_but_pauses_uncertain_submission(factory, monkeypatch, tmp_path):
    async with factory() as db:
        row = await db.get(FanqieWorkbench, "owned")
        row.run_status = "running"
        db.add(FanqieWorkbench(project_id="foreign", state=work.initial_state(), run_status="running"))
        db.add_all([
            FanqieQueueItem(project_id="owned", chapter_number=1, title="雨夜", plan="测试计划", status="generating"),
            FanqieQueueItem(project_id="foreign", chapter_number=1, title="雾散", plan="测试计划", status="submitting"),
        ])
        await db.commit()

    async def engine(_):
        return factory.kw["bind"]

    async def idle_loop():
        await asyncio.Event().wait()

    monkeypatch.setattr(work, "DATA_DIR", tmp_path)
    monkeypatch.setattr(work, "get_engine", engine)
    monkeypatch.setattr(work, "worker_loop", idle_loop)
    try:
        await work.initialize_workbench()
        async with factory() as db:
            rows = (await db.execute(select(FanqieQueueItem).order_by(FanqieQueueItem.project_id))).scalars().all()
            assert [(r.project_id, r.status) for r in rows] == [("foreign", "uncertain"), ("owned", "pending")]
            assert (await db.get(FanqieWorkbench, "foreign")).run_status == "paused"
            assert (await db.get(FanqieWorkbench, "owned")).run_status == "running"
    finally:
        await work.shutdown_workbench()


async def test_duplicate_start_is_serialized(client, monkeypatch):
    monkeypatch.setattr(api, "get_ai", fake_ai)
    a, b = await asyncio.gather(client.post(ROOT + "/run", json={"revision": 0}), client.post(ROOT + "/run", json={"revision": 0}))
    assert sorted([a.status_code, b.status_code]) == [200, 409]
    assert len((await client.get(ROOT)).json()["queue"]) == 2


async def test_accepted_feedback_is_added_only_to_future_chapters(client, factory, monkeypatch):
    FakeAI.calls.clear()
    await start(client, monkeypatch)
    await work.process_next("owned", factory, ai_factory=fake_ai)
    await client.post(ROOT + "/pause")
    state = (await client.get(ROOT)).json()
    assert (await client.put(ROOT + "/guidance", json={"revision": state["revision"], "message": "减少重复心理描写，增加行动"})).status_code == 200
    await start(client, monkeypatch)
    await work.process_next("owned", factory, ai_factory=fake_ai)
    assert "减少重复心理描写" not in FakeAI.calls[0]["prompt"]
    assert "减少重复心理描写" in FakeAI.calls[1]["prompt"]


async def test_create_workbench_skips_old_wizard(client, factory):
    response = await client.post('/api/fanqie/projects', json={"title": "新故事"})
    assert response.status_code == 200
    from app.models.project import Project
    async with factory() as db:
        project = await db.get(Project, response.json()["project_id"])
        assert project.user_id == "alice" and project.wizard_status == "completed"
