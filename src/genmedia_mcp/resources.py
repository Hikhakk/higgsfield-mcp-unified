"""MCP resources exposing the model catalog.

``genmedia://models`` returns the full catalog (including inferred models);
``genmedia://models/{kind}`` filters by kind. Clients that support resources
can subscribe to the catalog instead of calling list_models repeatedly.
"""

from __future__ import annotations

from typing import Any, cast, get_args

from fastmcp import FastMCP

from genmedia_mcp.models import Kind
from genmedia_mcp.tools import list_models

_KINDS = get_args(Kind)  # stays in sync with the Kind literal


def register_resources(mcp: FastMCP) -> None:
    @mcp.resource("genmedia://models")
    async def all_models() -> dict[str, Any]:
        """The full model catalog across providers, including inferred (unverified) models."""
        return await list_models(include_unverified=True)

    @mcp.resource("genmedia://models/{kind}")
    async def models_by_kind(kind: str) -> dict[str, Any]:
        """Models of a single kind: image, video, or speech."""
        if kind not in _KINDS:
            return {"count": 0, "models": [], "error": f"unknown kind: {kind!r}"}
        return await list_models(kind=cast(Kind, kind), include_unverified=True)
