"""Runtime settings, read from environment variables (set by the K8s ConfigMap)."""

import os
from dataclasses import dataclass
from functools import lru_cache


@dataclass(frozen=True)
class Settings:
    gemini_model: str
    allowed_namespaces: tuple[str, ...]
    max_log_lines: int
    max_tool_calls: int
    api_token: str | None


def _int_env(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except ValueError:
        return default


@lru_cache
def get_settings() -> Settings:
    namespaces = os.getenv("ALLOWED_NAMESPACES", "default")
    return Settings(
        gemini_model=os.getenv("GEMINI_MODEL", "gemini-3.5-flash"),
        allowed_namespaces=tuple(n.strip() for n in namespaces.split(",") if n.strip()),
        max_log_lines=_int_env("MAX_LOG_LINES", 100),
        max_tool_calls=_int_env("MAX_TOOL_CALLS", 8),
        # Optional shared token. If set, /ask requires "Authorization: Bearer <token>".
        api_token=os.getenv("AGENT_API_TOKEN") or None,
    )
