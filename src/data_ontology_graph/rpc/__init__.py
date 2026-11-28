from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from data_ontology_graph.rpc.protocol import JsonRpcDispatcher

__all__ = ["JsonRpcDispatcher"]


def __getattr__(name: str) -> Any:
    if name == "JsonRpcDispatcher":
        from data_ontology_graph.rpc.protocol import JsonRpcDispatcher

        return JsonRpcDispatcher
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
