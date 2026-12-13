import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from typing import Annotated, Any

import httpx
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from pydantic import BaseModel, Field

from ..config import AppConfig
from ..errors import ModelNotLoaded, XnchLlmError
from .media_worker import StubMediaWorker
from .orchestrator import Orchestrator, StatusReport
from .rag import RagClient, assemble_rag_messages
from .state import StateStore

logger = logging.getLogger(__name__)

_HTTP_STATUS = {
    "config_error": 400,
    "model_not_found": 404,
    "model_not_loaded": 409,
    "constraint_violation": 409,
    "vram_insufficient": 507,
    "port_in_use": 409,
    "model_load_failed": 500,
    "switch_failed": 500,
}


class Message(BaseModel):
    role: str
    content: str


class ChatRequest(BaseModel):
    messages: list[Message]
    model: str | None = None
    ctx: int | None = None
    session_id: str | None = None
    stream: bool = False
    use_rag: bool = False
    rag_k: int | None = None


class SecurityRequest(BaseModel):
    query: str
    code: str | None = None
    auto_load: bool = False


class WebuiRequest(BaseModel):
    prompt: str
    framework: str = "html"
    component: str = "page"
    auto_load: bool = False


class MediaRequest(BaseModel):
    prompt: str
    steps: int = Field(default=4, ge=1, le=50)
    model: str | None = None


def _media_not_installed() -> HTTPException:
    return HTTPException(status_code=501, detail="media worker not installed")


def _default_chat_model(running: set[str]) -> str:
    for preferred in ("ornith", "qwen3-14b", "coder-14b", "security", "uitars"):
        if preferred in running:
            return preferred
    raise ModelNotLoaded("no chat-capable model is loaded")


def create_app(
    orchestrator: Orchestrator,
    config: AppConfig,
    state: StateStore,
    rag: RagClient | None = None,
) -> FastAPI:
    async def _maintenance() -> None:
        while True:
            await asyncio.sleep(config.settings.reaper_interval_s)
            try:
                await orchestrator.reap_idle()
                await orchestrator.ensure_fallback()
            except Exception:  # keep the loop alive; the next pass may succeed
                logger.exception("maintenance pass failed")

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        await orchestrator.ensure_fallback(require_no_stack=True)
        task = asyncio.create_task(_maintenance())
        try:
            yield
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    app = FastAPI(title="xnch-llmd", lifespan=lifespan)
    security = HTTPBasic(auto_error=False)

    def check_auth(
        credentials: Annotated[HTTPBasicCredentials | None, Depends(security)] = None,
    ) -> None:
        auth = config.settings.auth
        if not auth.enabled:
            return
        if (
            credentials is None
            or credentials.username != auth.username
            or credentials.password != auth.password
        ):
            raise HTTPException(status_code=401, detail="invalid credentials")

    @app.exception_handler(XnchLlmError)
    async def _llm_error(_req: Request, exc: XnchLlmError) -> JSONResponse:
        return JSONResponse(
            status_code=_HTTP_STATUS.get(str(exc.code), 500),
            content={"error": str(exc), "code": str(exc.code)},
        )

    def _loaded_port(model: str) -> int:
        running = orchestrator.processes.running()
        if model not in running:
            raise ModelNotLoaded(
                f"model '{model}' is not loaded; activate a stack or load it first"
            )
        return running[model].port

    async def _chat_completion(port: int, payload: dict[str, Any]) -> httpx.Response:
        async with httpx.AsyncClient(timeout=None) as client:
            return await client.post(f"http://127.0.0.1:{port}/v1/chat/completions", json=payload)

    @app.get("/health")
    async def health() -> dict[str, Any]:
        return {"status": "ok"}

    @app.get("/status", dependencies=[Depends(check_auth)])
    async def status() -> dict[str, Any]:
        report: StatusReport = await orchestrator.status()
        return {
            "active_stack": report.active_stack,
            "reserve_gb": report.reserve_gb,
            "vram": (
                {
                    "total_mb": report.vram.total_mb,
                    "used_mb": report.vram.used_mb,
                    "free_mb": report.vram.free_mb,
                }
                if report.vram
                else None
            ),
            "models": [
                {
                    "name": m.name,
                    "state": m.state,
                    "pid": m.pid,
                    "port": m.port,
                    "ctx": m.ctx,
                    "est_vram_mb": m.est_vram_mb,
                }
                for m in report.models
            ],
        }

    @app.get("/stacks", dependencies=[Depends(check_auth)])
    async def stacks() -> dict[str, Any]:
        return {
            "active": state.get_active_stack(),
            "stacks": [
                {
                    "id": s.id,
                    "name": s.name,
                    "users": s.users,
                    "models": [m.model_dump() for m in s.models],
                }
                for s in config.stacks.values()
            ],
        }

    @app.post("/stacks/{stack_id}/activate", dependencies=[Depends(check_auth)])
    async def activate(stack_id: int, force: bool = False) -> dict[str, Any]:
        await orchestrator.activate(stack_id, force=force)
        return {"active_stack": stack_id}

    @app.post("/stacks/deactivate", dependencies=[Depends(check_auth)])
    async def deactivate() -> dict[str, Any]:
        await orchestrator.deactivate()
        return {"active_stack": None}

    @app.post("/models/{name}/load", dependencies=[Depends(check_auth)])
    async def load_model(name: str, force: bool = False) -> dict[str, Any]:
        await orchestrator.load_model(name, force=force)
        return {"model": name, "state": "running"}

    @app.post("/models/{name}/unload", dependencies=[Depends(check_auth)])
    async def unload_model(name: str) -> dict[str, Any]:
        await orchestrator.unload_model(name)
        return {"model": name, "state": "stopped"}

    @app.get("/models", dependencies=[Depends(check_auth)])
    async def models() -> dict[str, Any]:
        return {
            name: {"kind": spec.kind, "port": spec.port, "max_ctx": spec.max_ctx}
            for name, spec in config.models.items()
        }

    @app.post("/chat", dependencies=[Depends(check_auth)], response_model=None)
    async def chat(req: ChatRequest) -> StreamingResponse | dict[str, Any]:
        model = req.model or _default_chat_model(set(orchestrator.processes.running()))
        port = _loaded_port(model)
        messages = [m.model_dump() for m in req.messages]
        sources: list[dict[str, Any]] = []
        rag_warning: str | None = None
        if req.use_rag and rag is not None:
            query = next((m["content"] for m in reversed(messages) if m["role"] == "user"), "")
            try:
                chunks = rag.search(query, k=req.rag_k or config.settings.rag.k)
                messages = assemble_rag_messages(messages, chunks)
                sources = [
                    {
                        "source": c.get("path") or c.get("source_path"),
                        "citation": c.get("citation"),
                        "score": c.get("score"),
                    }
                    for c in chunks
                ]
            except httpx.HTTPError as exc:
                rag_warning = f"rag service unavailable: {exc}"
        payload = {"messages": messages, "stream": req.stream}
        if req.stream:

            async def gen() -> AsyncIterator[bytes]:
                async with (
                    httpx.AsyncClient(timeout=None) as client,
                    client.stream(
                        "POST", f"http://127.0.0.1:{port}/v1/chat/completions", json=payload
                    ) as resp,
                ):
                    async for chunk in resp.aiter_bytes():
                        yield chunk

            return StreamingResponse(gen(), media_type="text/event-stream")
        resp = await _chat_completion(port, payload)
        data = resp.json()
        content = data["choices"][0]["message"]["content"]
        if req.session_id:
            state.add_message(req.session_id, "user", req.messages[-1].content)
            state.add_message(req.session_id, "assistant", content)
        return {
            "content": content,
            "model": model,
            "usage": data.get("usage"),
            "sources": sources,
            "rag_warning": rag_warning,
        }

    @app.post("/security", dependencies=[Depends(check_auth)])
    async def security_query(req: SecurityRequest) -> dict[str, Any]:
        if req.auto_load:
            await orchestrator.load_model("security")
        port = _loaded_port("security")
        text = req.query + (f"\n\n```\n{req.code}\n```" if req.code else "")
        resp = await _chat_completion(
            port, {"messages": [{"role": "user", "content": text}], "stream": False}
        )
        return {"content": resp.json()["choices"][0]["message"]["content"], "model": "security"}

    @app.post("/webui", dependencies=[Depends(check_auth)])
    async def webui(req: WebuiRequest) -> dict[str, Any]:
        if req.auto_load:
            await orchestrator.load_model("coder-14b")
        port = _loaded_port("coder-14b")
        text = f"Generate a {req.component} using {req.framework}. {req.prompt}"
        resp = await _chat_completion(
            port, {"messages": [{"role": "user", "content": text}], "stream": False}
        )
        return {
            "code": resp.json()["choices"][0]["message"]["content"],
            "language": req.framework,
            "model": "coder-14b",
        }

    @app.post("/media/image", dependencies=[Depends(check_auth)])
    async def media_image(req: MediaRequest) -> dict[str, Any]:
        if isinstance(orchestrator.media, StubMediaWorker):
            raise _media_not_installed()
        model = req.model or "flux-schnell"
        await orchestrator.load_model(model)
        path = await orchestrator.media.generate_image(req.prompt, req.steps)
        return {"path": str(path), "model": model}

    @app.post("/media/video", dependencies=[Depends(check_auth)])
    async def media_video(req: MediaRequest) -> dict[str, Any]:
        if isinstance(orchestrator.media, StubMediaWorker):
            raise _media_not_installed()
        model = req.model or "wan21-14b"
        await orchestrator.load_model(model)
        path = await orchestrator.media.generate_video(req.prompt, req.steps)
        return {"path": str(path), "model": model}

    @app.get("/sessions/{session_id}", dependencies=[Depends(check_auth)])
    async def get_session(session_id: str) -> dict[str, Any]:
        session = state.get_session(session_id)
        if session is None:
            raise HTTPException(404, "session not found")
        return {
            "id": session.id,
            "title": session.title,
            "messages": [{"role": m.role, "content": m.content} for m in session.messages],
        }

    @app.get("/events", dependencies=[Depends(check_auth)])
    async def events(since: int = 0, limit: int = 100) -> dict[str, Any]:
        return {
            "events": [
                {"id": e.id, "ts": e.ts, "kind": e.kind, "model": e.model, "detail": e.detail}
                for e in state.events(since=since, limit=limit)
            ]
        }

    return app
