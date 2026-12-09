import asyncio
import stat

import pytest

from data_ontology_graph.rpc.protocol import (
    INVALID_PARAMS,
    INVALID_REQUEST,
    MAX_BATCH_SIZE,
    METHOD_NOT_FOUND,
    RESOURCE_NOT_FOUND,
    JsonRpcDispatcher,
)
from data_ontology_graph.rpc.server import GraphUnixServer
from testkit import ACCOUNT, LOAN_ACCOUNT, STATED, service_of
from testkit.builders import SEED, TENANT, fanout_service
from testkit.rpc import dispatch, rpc_call, temporary_socket_path

SERVICES = {"lending": service_of, "fanout": fanout_service, "stated": lambda: service_of(STATED)}


def _cases(service, method, base, code, *variants):
    return [(service, method, base | variant, code) for variant in variants or ({},)]


ERRORS = [
    # Method and request shape.
    ("lending", "graph.generate_sql", {}, METHOD_NOT_FOUND),
    ("lending", "graph.search", {"query": ""}, INVALID_PARAMS),
    ("lending", "graph.search", {"query": "customer", "kind": []}, INVALID_PARAMS),
    # Lookup.
    ("lending", "graph.get_dataset", {"node_id": "missing"}, RESOURCE_NOT_FOUND),
    ("lending", "graph.get_dataset", {"node_id": ACCOUNT, "identity_ids": ["missing_identity"]},
     RESOURCE_NOT_FOUND),
    *_cases("lending", "graph.get_dataset", {"node_id": ACCOUNT}, INVALID_PARAMS,
            {"detail": "verbose"}, {"column_names": []}, {"column_names": [""]},
            {"column_query": ""}, {"column_query": "   "},
            {"identity_ids": []}, {"identity_ids": [""]}),
    ("lending", "graph.get_relationship", {"edge_id": LOAN_ACCOUNT, "from_node_id": "missing"},
     INVALID_PARAMS),
    # Directed edges: presentation, bounds, and source filters.
    *_cases("lending", "graph.get_dataset_edges", {"node_id": ACCOUNT}, INVALID_PARAMS,
            {"response_format": "xml"}, {"limit": 1001}, {"detail": "verbose"},
            {"fields": {"edge": ["nope"]}}, {"from_dataset_columns": ["account_id"]},
            {"identity_id": "loan_identity"},
            {"identity_id": "region_identity", "from_dataset_columns": ["account_id"]}),
    # Directed-edge discovery: target filters, view, and threshold.
    ("fanout", "graph.get_dataset_edges", {"node_id": SEED, "target_identity_ids": ["missing"]},
     RESOURCE_NOT_FOUND),
    *_cases("fanout", "graph.get_dataset_edges", {"node_id": SEED}, INVALID_PARAMS,
            {"target_identity_ids": [""]}, {"target_identity_ids": "tenant_identity"},
            {"view": "unknown"}, {"fan_out_threshold": 0}, {"fan_out_threshold": 10_001}),
    # Entity-definition discovery.
    ("fanout", "graph.get_entity_definitions", {"identity_id": "missing"}, RESOURCE_NOT_FOUND),
    ("fanout", "graph.get_entity_definitions",
     {"identity_id": TENANT, "target_identity_ids": ["missing"]}, RESOURCE_NOT_FOUND),
    *_cases("fanout", "graph.get_entity_definitions", {"identity_id": TENANT}, INVALID_PARAMS,
            {"identity_id": ""}, {"target_identity_ids": [""]}, {"target_identity_ids": TENANT},
            {"target_identity_ids": ["a", "b", "c", "d", "e"]}, {"target_identity_ids": None},
            {"entity_universe": []}, {"entity_universe": ["invalid"]}, {"view": "invalid"},
            {"limit": 0}, {"limit": 1001}, {"dataset_threshold": 0}, {"dataset_threshold": 10001},
            {"response_format": "invalid"}, {"unexpected": True}),
    # Entity links.
    ("stated", "graph.get_entity_links", {"identity_id": "missing_identity"}, RESOURCE_NOT_FOUND),
    ("stated", "graph.get_entity_links",
     {"identity_id": "click_identity", "target_identity_ids": ["missing_identity"]},
     RESOURCE_NOT_FOUND),
    *_cases("stated", "graph.get_entity_links", {"identity_id": "click_identity"}, INVALID_PARAMS,
            {"link_kinds": "inferred"}, {"limit": 0}, {"multiplicity": []},
            {"avoid_identity_ids": ["click_identity"]}, {"target_identity_ids": [""]},
            {"avoid_identity_ids": ["impression_identity"], "target_identity_ids": ["impression_identity"]},
            {"cursor": "invalid"}),
    # Path search.
    *_cases("stated", "graph.find_paths",
            {"source_identity_id": "click_identity", "target_identity_id": "order_identity"}, INVALID_PARAMS,
            {"max_links": 0}, {"max_links": 7}, {"limit": 0}, {"link_kinds": "inferred"},
            {"multiplicity": []}, {"multiplicity": ["invalid"]}, {"order": "invalid"},
            {"participant_identity_ids": ["click_identity"]},
            {"participant_identity_ids": ["campaign_identity", "campaign_identity"]},
            {"avoid_identity_ids": ["order_identity"]},
            {"participation": "closed"},
            {"participation": "closed", "participant_identity_ids": ["campaign_identity"],
             "multiplicity": ["many:1"]},
            {"participation": "closed", "participant_identity_ids": ["campaign_identity"],
             "order": "converging"},
            {"participant_identity_ids": ["campaign_identity"], "shape": "independent"},
            {"k_unnamed": 1}, {"cursor": "invalid"}, {"unexpected": True}),
    ("stated", "graph.find_paths",
     {"source_identity_id": "click_identity", "target_identity_id": "missing_identity"}, RESOURCE_NOT_FOUND),
]


@pytest.mark.parametrize(("service", "method", "params", "code"), ERRORS)
def test_errors_map_to_json_rpc_codes(service: str, method: str, params: dict, code: int) -> None:
    response = dispatch(SERVICES[service](), method, params)
    assert response.get("error", {}).get("code") == code, response
    if code == RESOURCE_NOT_FOUND and "missing_identity" in str(params):
        assert "unknown identity missing_identity" in response["error"]["message"]


def test_dispatcher_requires_request_id_and_does_not_accept_notifications(lending_service) -> None:
    dispatcher = JsonRpcDispatcher(lending_service)
    missing_id = dispatcher.dispatch(
        {
            "jsonrpc": "2.0",
            "method": "graph.search",
            "params": {"query": "client"},
        }
    )
    assert missing_id["error"]["code"] == INVALID_REQUEST
    assert missing_id["error"]["message"] == "Request id is required"


def test_unix_socket_supports_multiple_clients_and_user_only_permissions(lending_service) -> None:
    async def exercise() -> None:
        with temporary_socket_path() as socket_path:
            server = GraphUnixServer(lending_service, socket_path)
            await server.start()
            try:
                assert stat.S_IMODE(socket_path.stat().st_mode) == 0o600
                first, second = await asyncio.gather(
                    rpc_call(socket_path, 1, "graph.search", {"query": "customer"}),
                    rpc_call(socket_path, 2, "graph.search", {"query": "loan"}),
                )
                assert first["id"] == 1
                assert second["id"] == 2
                assert any(group["match_rows"] for group in first["result"]["groups"])
                assert any(group["match_rows"] for group in second["result"]["groups"])

                follow_up = await rpc_call(
                    socket_path,
                    3,
                    "graph.get_dataset_edges",
                    {"node_id": "sqlite:lending.customer"},
                )
                assert follow_up["id"] == 3 and follow_up["result"]["datasets"]["rows"]
            finally:
                await server.close()
            assert not socket_path.exists()

    asyncio.run(exercise())


def test_server_refuses_to_replace_a_regular_file(lending_service) -> None:
    async def exercise() -> None:
        with temporary_socket_path() as socket_path:
            socket_path.write_text("do not replace", encoding="utf-8")
            server = GraphUnixServer(lending_service, socket_path)
            try:
                await server.start()
            except RuntimeError as error:
                assert "refusing to replace non-socket" in str(error)
            else:
                raise AssertionError("server replaced a non-socket path")

    asyncio.run(exercise())


def test_second_singleton_cannot_replace_active_socket(lending_service) -> None:
    async def exercise() -> None:
        with temporary_socket_path() as socket_path:
            first = GraphUnixServer(lending_service, socket_path)
            second = GraphUnixServer(lending_service, socket_path)
            await first.start()
            try:
                try:
                    await second.start()
                except RuntimeError as error:
                    assert "already listening" in str(error)
                else:
                    raise AssertionError("second singleton replaced the active socket")

                response = await rpc_call(
                    socket_path,
                    1,
                    "graph.snapshot_info",
                    {},
                )
                assert response["result"]["node_count"] == 5
            finally:
                await first.close()

    asyncio.run(exercise())


def test_dispatcher_ordered_batch_preserves_order_isolates_errors_and_enforces_bounds(lending_service) -> None:
    dispatcher = JsonRpcDispatcher(lending_service)
    empty = dispatcher.dispatch([])
    assert empty["error"]["code"] == INVALID_REQUEST

    oversized = dispatcher.dispatch(
        [{"jsonrpc": "2.0", "id": i, "method": "graph.snapshot_info", "params": {}}
         for i in range(MAX_BATCH_SIZE + 1)]
    )
    assert oversized["error"]["code"] == INVALID_REQUEST

    reversed_edge = "-".join(reversed(LOAN_ACCOUNT.split("-")))
    batch = [
        {"jsonrpc": "2.0", "id": "a", "method": "graph.snapshot_info", "params": {}},
        {"jsonrpc": "2.0", "id": "b", "method": "graph.get_dataset",
         "params": {"node_id": "missing"}},
        {"jsonrpc": "2.0", "id": "c", "method": "graph.get_dataset",
         "params": {"node_id": ACCOUNT, "detail": "standard"}},
        {"jsonrpc": "2.0", "method": "graph.snapshot_info", "params": {}},
        [{"jsonrpc": "2.0", "id": "nested", "method": "graph.snapshot_info", "params": {}}],
        {"jsonrpc": "2.0", "id": "d", "method": "graph.get_relationship",
         "params": {"edge_id": reversed_edge}},
    ]
    responses = dispatcher.dispatch(batch)
    assert isinstance(responses, list) and len(responses) == len(batch)
    assert responses[0]["id"] == "a" and responses[0]["result"]["api_version"] == "1"
    assert responses[1]["id"] == "b" and responses[1]["error"]["code"] == RESOURCE_NOT_FOUND
    assert responses[2]["id"] == "c" and responses[2]["result"]["filtered"] is True
    assert "columns" not in responses[2]["result"]
    assert responses[3]["error"]["code"] == INVALID_REQUEST
    assert responses[4]["error"]["code"] == INVALID_REQUEST
    assert responses[5]["id"] == "d" and responses[5]["result"]["edge_id"] == LOAN_ACCOUNT


def test_unix_socket_ordered_batch_executes_mixed_and_navigation_calls(lending_service) -> None:
    import json

    async def raw_send(socket_path, payload):
        reader, writer = await asyncio.open_unix_connection(str(socket_path))
        try:
            writer.write(json.dumps(payload, separators=(",", ":")).encode("utf-8") + b"\n")
            await writer.drain()
            line = await reader.readline()
            return json.loads(line)
        finally:
            writer.close()
            await writer.wait_closed()

    async def exercise() -> None:
        with temporary_socket_path() as socket_path:
            server = GraphUnixServer(lending_service, socket_path)
            await server.start()
            try:
                assert (await raw_send(socket_path, []))["error"]["code"] == INVALID_REQUEST
                too_many = [
                    {"jsonrpc": "2.0", "id": i, "method": "graph.snapshot_info", "params": {}}
                    for i in range(MAX_BATCH_SIZE + 1)
                ]
                assert (await raw_send(socket_path, too_many))["error"]["code"] == INVALID_REQUEST

                payload = [
                    {"jsonrpc": "2.0", "id": 1, "method": "graph.get_dataset",
                     "params": {"node_id": ACCOUNT, "detail": "essential"}},
                    {"jsonrpc": "2.0", "id": 2, "method": "graph.get_entity_links",
                     "params": {"identity_id": "account_identity", "target_identity_ids": ["region_identity"]}},
                    {"jsonrpc": "2.0", "id": 3, "method": "graph.get_dataset",
                     "params": {"node_id": "does_not_exist"}},
                    {"jsonrpc": "2.0", "id": 4, "method": "graph.get_dataset_edges",
                     "params": {"node_id": ACCOUNT, "detail": "essential"}},
                ]
                replies = await raw_send(socket_path, payload)
                assert [r["id"] for r in replies] == [1, 2, 3, 4]
                assert replies[0]["result"]["node_id"] == ACCOUNT
                assert [item["identity_id"] for item in replies[1]["result"]["links"]] == ["region_identity"]
                assert replies[2]["error"]["code"] == RESOURCE_NOT_FOUND
                assert replies[3]["result"]["node_id"] == ACCOUNT
            finally:
                await server.close()

    asyncio.run(exercise())
