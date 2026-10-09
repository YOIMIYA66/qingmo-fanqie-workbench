import pytest_asyncio
from fastapi import FastAPI, Request
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base, get_db
from app.api.fanqie import router
from app.models.project import Project
from app.models.fanqie import FanqieWorkbench
from app.services.fanqie_workbench import digest, initial_state


@pytest_asyncio.fixture
async def factory(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'test.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    state = initial_state()
    state["config"].update(chapter_count=2, target_words=1000, interval_seconds=5, topic="小镇验尸学徒追查盐税案")
    state["outline"] = {"premise": "验尸学徒依靠观察揭开小镇的秘密与权力交易", "ending": "主角揭露真相并与师父和解", "chapters": [
        {"number": 1, "title": "雨夜来客", "synopsis": "学徒在雨夜收到一具身份不明的尸体，发现盐税账册的线索"},
        {"number": 2, "title": "案卷归来", "synopsis": "学徒找到失踪的账册，揭开谜底并与师父和解，完成全书结局"},
    ]}
    state["confirmed_hash"] = digest(state["outline"])
    async with maker() as db:
        db.add_all([Project(id="owned", user_id="alice", title="测试小说"), Project(id="foreign", user_id="bob", title="他人小说")])
        await db.flush()
        db.add(FanqieWorkbench(project_id="owned", state=state))
        await db.commit()
    yield maker
    await engine.dispose()


@pytest_asyncio.fixture
async def client(factory):
    app = FastAPI()

    @app.middleware("http")
    async def identity(request: Request, call_next):
        request.state.user_id = request.headers.get("x-test-user")
        return await call_next(request)

    async def session():
        async with factory() as db:
            yield db

    app.dependency_overrides[get_db] = session
    app.include_router(router, prefix="/api")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver", headers={"x-test-user": "alice"}) as c:
        yield c
