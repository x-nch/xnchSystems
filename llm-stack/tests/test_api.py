import httpx
import pytest

from test_orchestrator import _config, _orchestrator
from xnch_llm.daemon.app import create_app


@pytest.fixture
async def make_client(tmp_path):
    orchs = []
    clients = []

    def factory(media=None, rag=None):
        config = _config(tmp_path)
        orch = _orchestrator(config, tmp_path, media=media)
        transport = httpx.ASGITransport(app=create_app(orch, config, orch.state, rag=rag))
        client = httpx.AsyncClient(transport=transport, base_url="http://test")
        orchs.append(orch)
        clients.append(client)
        return client

    yield factory
    for c in clients:
        await c.aclose()
    for o in orchs:
        await o.deactivate()


@pytest.fixture
async def client(make_client):
    return make_client()


async def test_health(client):
    resp = await client.get("/health")
    assert resp.json() == {"status": "ok"}


async def test_stacks_listing(client):
    data = (await client.get("/stacks")).json()
    assert {s["id"] for s in data["stacks"]} == {1, 2, 3}


async def test_activate_and_status(client):
    assert (await client.post("/stacks/1/activate")).status_code == 200
    status = (await client.get("/status")).json()
    assert status["active_stack"] == 1
    ornith = next(m for m in status["models"] if m["name"] == "ornith")
    assert ornith["state"] == "running"


async def test_activate_unknown_stack_404(client):
    assert (await client.post("/stacks/99/activate")).status_code == 404


async def test_chat_proxies_to_loaded_model(client):
    await client.post("/stacks/1/activate")
    resp = await client.post(
        "/chat",
        json={"messages": [{"role": "user", "content": "hi"}], "model": "ornith", "stream": False},
    )
    assert resp.status_code == 200
    assert resp.json()["content"] == "hello from fake"


async def test_chat_streaming(client):
    await client.post("/stacks/1/activate")
    async with client.stream(
        "POST",
        "/chat",
        json={"messages": [{"role": "user", "content": "hi"}], "model": "ornith", "stream": True},
    ) as resp:
        body = (await resp.aread()).decode()
    assert resp.status_code == 200
    assert "hello" in body
    assert "[DONE]" in body


async def test_chat_unloaded_model_409(client):
    resp = await client.post(
        "/chat",
        json={"messages": [{"role": "user", "content": "hi"}], "model": "ornith", "stream": False},
    )
    assert resp.status_code == 409


async def test_webui_requires_coder_model(client):
    resp = await client.post("/webui", json={"prompt": "make a table"})
    assert resp.status_code == 409


async def test_media_stub_501(client):
    assert (await client.post("/media/image", json={"prompt": "x"})).status_code == 501
    assert (await client.post("/media/video", json={"prompt": "x"})).status_code == 501


async def test_events_listing(client):
    await client.post("/stacks/1/activate")
    data = (await client.get("/events")).json()
    kinds = [e["kind"] for e in data["events"]]
    assert "stack_activated" in kinds


async def test_sessions_missing_404(client):
    resp = await client.get("/sessions/missing")
    assert resp.status_code == 404


async def test_media_image_with_worker(make_client, tmp_path):
    from xnch_llm.daemon.media_worker import FakeMediaWorker

    fake = FakeMediaWorker(image_path=tmp_path / "img.png")
    client = make_client(media=fake)
    resp = await client.post("/media/image", json={"prompt": "a cat", "steps": 4})
    assert resp.status_code == 200
    assert resp.json()["path"] == str(tmp_path / "img.png")
    assert ("load", "flux-schnell") in fake.calls
    assert ("image", "a cat") in fake.calls


async def test_media_video_blocked_by_mutex(make_client):
    from xnch_llm.daemon.media_worker import FakeMediaWorker

    client = make_client(media=FakeMediaWorker())
    await client.post("/stacks/2/activate")  # qwen3 resident
    resp = await client.post("/media/video", json={"prompt": "a dog"})
    assert resp.status_code == 409


async def test_chat_with_rag_returns_sources(make_client):
    from xnch_llm.daemon.rag import FakeRagClient

    rag = FakeRagClient(
        results=[
            {"source_path": "/docs/a.md", "content": "alpha", "score": 0.9},
            {"source_path": "/docs/b.md", "content": "beta", "score": 0.8},
        ]
    )
    client = make_client(rag=rag)
    await client.post("/stacks/1/activate")
    resp = await client.post(
        "/chat",
        json={"messages": [{"role": "user", "content": "what is alpha?"}], "use_rag": True},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert [s["source"] for s in body["sources"]] == ["/docs/a.md", "/docs/b.md"]
    assert rag.queries == ["what is alpha?"]


async def test_chat_with_rag_down_warns_but_answers(make_client):
    from xnch_llm.daemon.rag import FakeRagClient

    rag = FakeRagClient(error=httpx.ConnectError("connection refused"))
    client = make_client(rag=rag)
    await client.post("/stacks/1/activate")
    resp = await client.post(
        "/chat",
        json={"messages": [{"role": "user", "content": "hi"}], "use_rag": True},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["content"] == "hello from fake"
    assert "rag service unavailable" in body["rag_warning"]


async def test_lifespan_loads_fallback_on_startup(tmp_path):
    config = _config(tmp_path)
    orch = _orchestrator(config, tmp_path)
    app = create_app(orch, config, orch.state)
    async with app.router.lifespan_context(app):
        assert "ornith" in orch.processes.running()
    await orch.deactivate()


async def test_lifespan_keeps_running_model(tmp_path):
    config = _config(tmp_path)
    orch = _orchestrator(config, tmp_path)
    await orch.load_model("qwen3")
    app = create_app(orch, config, orch.state)
    async with app.router.lifespan_context(app):
        assert "ornith" not in orch.processes.running()
        assert "qwen3" in orch.processes.running()
    await orch.deactivate()
