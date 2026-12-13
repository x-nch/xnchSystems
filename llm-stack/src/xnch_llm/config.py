from enum import StrEnum
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field, model_validator

from .errors import ConfigError


class ModelKind(StrEnum):
    LLAMA = "llama"
    DIFFUSERS = "diffusers"
    CPU = "cpu"


class ModelSpec(BaseModel):
    kind: ModelKind
    path: str | None = None
    mmproj: str | None = None
    hf_id: str | None = None
    port: int | None = Field(default=None, ge=1024, le=65535)
    max_ctx: int = 32768
    default_ctx: int = 8192
    ngl: int = 99
    weight_mb: int = 0
    kv_mb_per_token: float = 0.0
    extra_args: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check_kind(self) -> "ModelSpec":
        if self.kind == ModelKind.LLAMA:
            if not self.path:
                raise ValueError("llama model requires 'path'")
            if self.port is None:
                raise ValueError("llama model requires 'port'")
        elif self.port is not None:
            raise ValueError("only llama models may declare a port")
        return self


class StackModel(BaseModel):
    name: str
    ctx: int | None = None
    resident: bool = False
    idle_timeout_s: int | None = None


class StackSpec(BaseModel):
    id: int
    name: str
    users: int = 1
    parallel: int = 1
    main_ctx: int | None = None
    agent_ctx: int | None = None
    models: list[StackModel]

    def model(self, name: str) -> StackModel | None:
        return next((m for m in self.models if m.name == name), None)


class Constraints(BaseModel):
    mutex: list[list[str]] = Field(default_factory=list)
    max_concurrent_gen: int = 1


class DaemonSettings(BaseModel):
    host: str = "127.0.0.1"
    port: int = 8765


class AuthSettings(BaseModel):
    enabled: bool = False
    username: str = "xnch"
    password: str = ""


class RagSettings(BaseModel):
    base_url: str = "http://127.0.0.1:8000"
    k: int = 8
    timeout_s: float = 30.0


class Settings(BaseModel):
    daemon: DaemonSettings = Field(default_factory=DaemonSettings)
    data_dir: Path = Path.home() / ".xnch" / "data" / "llm-stack"
    llama_server: str = "llama-server"
    auth: AuthSettings = Field(default_factory=AuthSettings)
    rag: RagSettings = Field(default_factory=RagSettings)
    vram_reserve_gb: float = 3.0
    health_timeout_s: int = 180
    stop_timeout_s: int = 10
    fallback_model: str = "ornith"
    reaper_interval_s: float = 60.0


class AppConfig(BaseModel):
    models: dict[str, ModelSpec]
    constraints: Constraints
    stacks: dict[int, StackSpec]
    settings: Settings

    @model_validator(mode="after")
    def _cross_checks(self) -> "AppConfig":
        ports: dict[int, str] = {}
        for name, spec in self.models.items():
            if spec.port is None:
                continue
            if spec.port in ports:
                raise ValueError(
                    f"duplicate port {spec.port} for models '{ports[spec.port]}' and '{name}'"
                )
            ports[spec.port] = name
        for stack in self.stacks.values():
            for ref in stack.models:
                model_spec = self.models.get(ref.name)
                if model_spec is None:
                    raise ValueError(f"stack {stack.id}: unknown model '{ref.name}'")
                if (
                    ref.ctx is not None
                    and model_spec.kind == ModelKind.LLAMA
                    and ref.ctx > model_spec.max_ctx
                ):
                    raise ValueError(
                        f"stack {stack.id}: ctx {ref.ctx} for '{ref.name}' "
                        f"exceeds max_ctx {model_spec.max_ctx}"
                    )
        for pair in self.constraints.mutex:
            for name in pair:
                if name not in self.models:
                    raise ValueError(f"mutex rule references unknown model '{name}'")
        return self


def _read_yaml(path: Path) -> dict[str, Any]:
    try:
        return yaml.safe_load(path.read_text()) or {}
    except FileNotFoundError as exc:
        raise ConfigError(f"missing config file: {path}") from exc
    except yaml.YAMLError as exc:
        raise ConfigError(f"invalid YAML in {path}: {exc}") from exc


def load_config(config_dir: Path) -> AppConfig:
    models = _read_yaml(config_dir / "models.yaml").get("models", {})
    constraints = _read_yaml(config_dir / "constraints.yaml")
    settings = _read_yaml(config_dir / "settings.yaml")
    stacks: dict[int, dict[str, Any]] = {}
    for stack_file in sorted((config_dir / "stacks").glob("stack*.yaml")):
        data = _read_yaml(stack_file)
        stacks[int(data["id"])] = data
    try:
        return AppConfig(
            models={name: ModelSpec(**spec) for name, spec in models.items()},
            constraints=Constraints(**constraints),
            stacks={sid: StackSpec(**data) for sid, data in stacks.items()},
            settings=Settings(**settings),
        )
    except ConfigError:
        raise
    except Exception as exc:  # pydantic ValidationError → ConfigError
        raise ConfigError(str(exc)) from exc
