from __future__ import annotations

from threading import Event
from typing import Any, Callable

from pydantic import BaseModel, ValidationError

from data_ontology_graph.query.entity_paths import RequestCancelledError
from data_ontology_graph.service.contracts import (
    DatasetEdgesRequest,
    DatasetRequest,
    EntityDefinitionsRequest,
    EntityLinksRequest,
    FindConnectingSubgraphsRequest,
    FindIndependentRoutesRequest,
    FindPathsRequest,
    RelationshipRequest,
    SearchRequest,
)
from data_ontology_graph.service.read import GraphReadService


PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603
RESOURCE_NOT_FOUND = -32004
REQUEST_CANCELLED = -32008
MAX_BATCH_SIZE = 50


class JsonRpcDispatcher:
    def __init__(self, service: GraphReadService) -> None:
        self.service = service
        self._methods: dict[str, Callable[..., Any]] = {
            "graph.snapshot_info": self._snapshot_info,
            "graph.search": self._search,
            "graph.get_entity_definitions": self._get_entity_definitions,
            "graph.get_dataset": self._get_dataset,
            "graph.get_relationship": self._get_relationship,
            "graph.get_entity_links": self._get_entity_links,
            "graph.get_dataset_edges": self._get_dataset_edges,
            "graph.find_paths": self._find_paths,
            "graph.find_independent_routes": self._find_independent_routes,
            "graph.find_connecting_subgraphs": self._find_connecting_subgraphs,
        }
        self._cancellable_methods = frozenset(
            {
                self._get_entity_definitions,
                self._get_entity_links,
                self._get_dataset_edges,
                self._find_paths,
                self._find_independent_routes,
                self._find_connecting_subgraphs,
            }
        )

    def dispatch(
        self,
        message: object,
        cancel_event: Event | None = None,
    ) -> dict[str, Any] | list[dict[str, Any]]:
        if isinstance(message, list):
            if not message:
                return error_response(None, INVALID_REQUEST, "Batch request must not be empty")
            if len(message) > MAX_BATCH_SIZE:
                return error_response(
                    None,
                    INVALID_REQUEST,
                    f"Batch size exceeds maximum of {MAX_BATCH_SIZE}",
                )
            return [self.dispatch_one(item, cancel_event) for item in message]
        return self.dispatch_one(message, cancel_event)

    def dispatch_one(self, message: object, cancel_event: Event | None = None) -> dict[str, Any]:
        if not isinstance(message, dict):
            return error_response(None, INVALID_REQUEST, "Invalid Request")
        if "id" not in message:
            return error_response(None, INVALID_REQUEST, "Request id is required")
        request_id = message.get("id")
        if message.get("jsonrpc") != "2.0" or not isinstance(message.get("method"), str):
            return error_response(request_id, INVALID_REQUEST, "Invalid Request")
        params = message.get("params", {})
        if not isinstance(params, dict):
            return error_response(request_id, INVALID_PARAMS, "Invalid params")

        method = self._methods.get(message["method"])
        if method is None:
            return error_response(request_id, METHOD_NOT_FOUND, "Method not found")

        try:
            if method in self._cancellable_methods:
                result = _json_value(method(params, cancel_event))
            else:
                result = _json_value(method(params))
        except ValidationError as error:
            response = error_response(
                request_id,
                INVALID_PARAMS,
                "Invalid params",
                error.errors(include_url=False, include_context=False),
            )
        except KeyError as error:
            response = error_response(
                request_id,
                RESOURCE_NOT_FOUND,
                str(error).strip("'"),
            )
        except ValueError as error:
            response = error_response(request_id, INVALID_PARAMS, str(error))
        except (RequestCancelledError, InterruptedError) as error:
            response = error_response(
                request_id,
                REQUEST_CANCELLED,
                str(error) or "Request cancelled",
            )
        except Exception:
            response = error_response(request_id, INTERNAL_ERROR, "Internal error")
        else:
            response = {"jsonrpc": "2.0", "id": request_id, "result": result}

        return response

    def _snapshot_info(self, params: dict[str, Any]) -> Any:
        _require_empty(params)
        return self.service.snapshot_info()

    def _search(self, params: dict[str, Any]) -> Any:
        return self.service.search(SearchRequest.model_validate(params))

    def _get_entity_definitions(
        self, params: dict[str, Any], cancel_event: Event | None = None
    ) -> Any:
        request = EntityDefinitionsRequest.model_validate(params)
        return self.service.get_entity_definitions(**request.model_dump(), cancel_event=cancel_event)

    def _get_dataset(self, params: dict[str, Any]) -> Any:
        request = DatasetRequest.model_validate(params)
        return self.service.get_dataset(
            request.node_id,
            detail=request.detail,
            column_names=request.column_names,
            column_query=request.column_query,
            identity_ids=request.identity_ids,
        )

    def _get_relationship(self, params: dict[str, Any]) -> Any:
        request = RelationshipRequest.model_validate(params)
        return self.service.get_relationship(
            request.edge_id,
            request.from_node_id,
            request.response_format,
            request.from_dataset_columns,
        )

    def _get_dataset_edges(
        self, params: dict[str, Any], cancel_event: Event | None = None
    ) -> Any:
        request = DatasetEdgesRequest.model_validate(params)
        return self.service.get_dataset_edges(**request.model_dump(), cancel_event=cancel_event)

    def _get_entity_links(
        self, params: dict[str, Any], cancel_event: Event | None = None
    ) -> Any:
        return self.service.get_entity_links(
            EntityLinksRequest.model_validate(params), cancel_event
        )

    def _find_paths(self, params: dict[str, Any], cancel_event: Event | None = None) -> Any:
        return self.service.find_paths(FindPathsRequest.model_validate(params), cancel_event)

    def _find_independent_routes(
        self, params: dict[str, Any], cancel_event: Event | None = None
    ) -> Any:
        return self.service.find_independent_routes(
            FindIndependentRoutesRequest.model_validate(params), cancel_event
        )

    def _find_connecting_subgraphs(
        self, params: dict[str, Any], cancel_event: Event | None = None
    ) -> Any:
        return self.service.find_connecting_subgraphs(
            FindConnectingSubgraphsRequest.model_validate(params), cancel_event
        )


def error_response(
    request_id: object,
    code: int,
    message: str,
    data: object | None = None,
) -> dict[str, Any]:
    error: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        error["data"] = data
    return {"jsonrpc": "2.0", "id": request_id, "error": error}


def _json_value(value: object) -> object:
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    if isinstance(value, list):
        return [_json_value(item) for item in value]
    return value


def _require_empty(params: dict[str, Any]) -> None:
    if params:
        raise ValueError("graph.snapshot_info accepts no parameters")
