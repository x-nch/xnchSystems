import base64
import json
import os
from pathlib import Path
from typing import Annotated, Any

import typer

from ..clients.rest import RestClient

app = typer.Typer(help="Control the RTX 3090 LLM stack", no_args_is_help=True)
stack_app = typer.Typer(help="Stack profiles", no_args_is_help=True)
model_app = typer.Typer(help="Individual models", no_args_is_help=True)
app.add_typer(stack_app, name="stack")
app.add_typer(model_app, name="model")


def _client() -> RestClient:
    return RestClient(os.environ.get("XNCH_LLM_URL", "http://127.0.0.1:8765"))


def _print(data: Any) -> None:
    typer.echo(json.dumps(data, indent=2, default=str))


@app.command()
def serve(
    host: str | None = None,
    port: int | None = None,
    config_dir: Annotated[Path, typer.Option("--config-dir")] = Path("config"),
) -> None:
    """Run the xnch-llmd daemon."""
    import uvicorn

    from ..config import load_config
    from ..daemon.app import create_app
    from ..daemon.constraints import ConstraintChecker
    from ..daemon.orchestrator import Orchestrator
    from ..daemon.process_manager import ProcessManager
    from ..daemon.rag import HttpRagClient
    from ..daemon.state import StateStore
    from ..daemon.vram import NvidiaSmiProvider

    cfg = load_config(config_dir)
    data_dir = Path(cfg.settings.data_dir).expanduser()
    state = StateStore(data_dir / "state.db")
    state.init_schema()
    orch = Orchestrator(
        config=cfg,
        processes=ProcessManager(
            cfg.settings.llama_server,
            data_dir / "logs",
            health_timeout_s=cfg.settings.health_timeout_s,
            stop_timeout_s=cfg.settings.stop_timeout_s,
        ),
        vram=NvidiaSmiProvider(),
        state=state,
        constraints=ConstraintChecker(cfg.constraints),
    )
    rag = HttpRagClient(cfg.settings.rag.base_url, timeout=cfg.settings.rag.timeout_s)
    uvicorn.run(
        create_app(orch, cfg, state, rag=rag),
        host=host or cfg.settings.daemon.host,
        port=port or cfg.settings.daemon.port,
    )


@app.command()
def ui(
    daemon_url: Annotated[str, typer.Option("--daemon-url")] = "http://127.0.0.1:8765",
) -> None:
    """Launch the Gradio UI."""
    from ..ui.app import main as ui_main

    ui_main(daemon_url)


@stack_app.command("list")
def stack_list() -> None:
    _print(_client().stacks())


@stack_app.command("status")
def stack_status() -> None:
    _print(_client().status())


@stack_app.command("activate")
def stack_activate(stack_id: int, force: bool = False) -> None:
    _print(_client().activate(stack_id, force=force))


@stack_app.command("off")
def stack_off() -> None:
    _print(_client().deactivate())


@model_app.command("list")
def model_list() -> None:
    _print(_client().status()["models"])


@model_app.command("load")
def model_load(name: str) -> None:
    _print(_client().load(name))


@model_app.command("unload")
def model_unload(name: str) -> None:
    _print(_client().unload(name))


@app.command()
def vram() -> None:
    _print(_client().status().get("vram"))


@app.command()
def chat(message: str, model: str | None = None, stream: bool = False, rag: bool = False) -> None:
    _print(_client().chat([{"role": "user", "content": message}], model=model, use_rag=rag))


@app.command("computer-use")
def computer_use(image: Path, task: str) -> None:
    payload = {"image_b64": base64.b64encode(image.read_bytes()).decode(), "task": task}
    _print(_client().post_json("/computer-use", payload, timeout=None))


@app.command()
def security(query: str, file: Path | None = None) -> None:
    code = file.read_text() if file else None
    _print(_client().post_json("/security", {"query": query, "code": code}, timeout=None))


@app.command()
def webui(prompt: str, framework: str = "html", component: str = "page") -> None:
    _print(
        _client().post_json(
            "/webui",
            {"prompt": prompt, "framework": framework, "component": component},
            timeout=None,
        )
    )


@app.command()
def events(since: int = 0) -> None:
    _print(_client().events(since=since))
