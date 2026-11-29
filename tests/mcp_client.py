"""Test client that returns tool errors instead of raising them."""

from typing import Any

from fastmcp import Client as _Client


class Client(_Client):
    async def call_tool(
        self, name: str, arguments: dict[str, Any] | None = None, **kwargs: Any
    ) -> Any:
        kwargs.setdefault("raise_on_error", False)
        return await super().call_tool(name, arguments, **kwargs)
