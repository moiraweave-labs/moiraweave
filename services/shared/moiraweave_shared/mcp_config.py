"""Deployment-owned registry of trusted read-only MCP servers."""

import os
from typing import Annotated
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, field_validator

ServerName = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,31}$")]
ToolName = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{1,64}$")]


class ServerConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    url: str
    tools: list[ToolName] = Field(min_length=1, max_length=32)

    @field_validator("url")
    @classmethod
    def validate_url(cls, value: str) -> str:
        parsed = urlsplit(value)
        if (
            not parsed.hostname
            or parsed.username is not None
            or parsed.query
            or parsed.fragment
            or parsed.port == 0
            or any(c.isspace() for c in value)
            or "\\" in value
            or not (
                parsed.scheme == "https"
                or (parsed.scheme == "http" and parsed.hostname in {"127.0.0.1", "::1"})
            )
        ):
            raise ValueError(
                "Use HTTPS or a loopback HTTP address without credentials."
            )
        return value


_registry = TypeAdapter(dict[ServerName, ServerConfig])


def servers() -> dict[str, ServerConfig]:
    try:
        return _registry.validate_json(os.getenv("MOIRA_MCP_SERVERS") or "{}")
    except ValueError:
        raise ValueError("Invalid MOIRA_MCP_SERVERS configuration.") from None


def resolve(name: str, tools: list[str]) -> ServerConfig:
    config = servers().get(name)
    if (
        not config
        or not tools
        or not set(tools).issubset(config.tools)
        or len(set(tools)) != len(tools)
    ):
        raise ValueError("Choose permitted tools from one configured MCP server.")
    return config
