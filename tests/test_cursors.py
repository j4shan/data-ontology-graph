"""Removed Phase 1/legacy paging, cursor, view, and mode parameters return INVALID_PARAMS with hints."""

import json

import pytest

from data_ontology_graph.rpc.protocol import INVALID_PARAMS
from testkit import ACCOUNT, STATED, service_of
from testkit.rpc import dispatch


REMOVED_PARAM_CASES = [
    ("graph.get_dataset_edges", {"node_id": ACCOUNT, "cursor": "abc"}, "cursor"),
    ("graph.get_dataset_edges", {"node_id": ACCOUNT, "limit": 10}, "limit"),
    ("graph.get_dataset_edges", {"node_id": ACCOUNT, "view": "aggregated"}, "view"),
    ("graph.get_dataset_edges", {"node_id": ACCOUNT, "fan_out_threshold": 50}, "fan_out_threshold"),
    ("graph.get_dataset_edges", {"node_id": ACCOUNT, "detail": "essential"}, "essential"),
    ("graph.get_entity_definitions", {"identity_id": "account_identity", "cursor": "abc"}, "cursor"),
    ("graph.get_entity_definitions", {"identity_id": "account_identity", "limit": 10}, "limit"),
    ("graph.get_entity_definitions", {"identity_id": "account_identity", "view": "aggregated"}, "view"),
    ("graph.get_entity_definitions", {"identity_id": "account_identity", "dataset_threshold": 50}, "dataset_threshold"),
    ("graph.get_dataset", {"node_id": ACCOUNT, "detail": "essential"}, "essential"),
    ("graph.get_entity_links", {"identity_id": "click_identity", "cursor": "abc"}, "cursor"),
    ("graph.get_entity_links", {"identity_id": "click_identity", "limit": 10}, "limit"),
    ("graph.get_entity_links", {"identity_id": "click_identity", "link_kinds": "all"}, "link_kinds"),
    ("graph.get_entity_links", {"identity_id": "click_identity", "detail": "essential"}, "essential"),
    (
        "graph.find_paths",
        {"source_identity_id": "click_identity", "target_identity_id": "impression_identity", "cursor": "abc"},
        "cursor",
    ),
    (
        "graph.find_paths",
        {"source_identity_id": "click_identity", "target_identity_id": "impression_identity", "link_kinds": "stated"},
        "link_kinds",
    ),
    (
        "graph.find_paths",
        {"source_identity_id": "click_identity", "target_identity_id": "impression_identity", "exclude_restatements": False},
        "exclude_restatements",
    ),
    (
        "graph.find_paths",
        {"source_identity_id": "click_identity", "target_identity_id": "impression_identity", "participation": "closed"},
        "find_connecting_subgraphs",
    ),
    (
        "graph.find_paths",
        {"source_identity_id": "click_identity", "target_identity_id": "impression_identity", "shape": "independent"},
        "find_independent_routes",
    ),
    (
        "graph.find_paths",
        {"source_identity_id": "click_identity", "target_identity_id": "impression_identity", "participant_identity_ids": ["hashed_id_identity"]},
        "via_identity_ids",
    ),
    (
        "graph.find_paths",
        {"source_identity_id": "click_identity", "target_identity_id": "impression_identity", "k_unnamed": 1},
        "find_connecting_subgraphs",
    ),
    (
        "graph.find_independent_routes",
        {
            "source_identity_id": "click_identity",
            "target_identity_id": "impression_identity",
            "participant_identity_ids": ["hashed_id_identity", "conversion_identity"],
            "via_identity_ids": ["order_identity"],
        },
        "find_paths",
    ),
    (
        "graph.find_connecting_subgraphs",
        {
            "source_identity_id": "click_identity",
            "target_identity_id": "impression_identity",
            "participant_identity_ids": ["hashed_id_identity"],
            "match_existence": ["always"],
        },
        "match_existence",
    ),
    (
        "graph.find_connecting_subgraphs",
        {
            "source_identity_id": "click_identity",
            "target_identity_id": "impression_identity",
            "participant_identity_ids": ["hashed_id_identity"],
            "order": "converging",
        },
        "order",
    ),
]


@pytest.mark.parametrize(("method", "params", "hint"), REMOVED_PARAM_CASES)
def test_removed_and_misplaced_params_return_invalid_params_with_hint(
    method: str, params: dict, hint: str
) -> None:
    service = service_of(STATED) if "click_identity" in json.dumps(params) else service_of()
    response = dispatch(service, method, params)
    assert response["error"]["code"] == INVALID_PARAMS
    detail = response["error"]["message"] + json.dumps(response["error"].get("data"))
    assert hint in detail
