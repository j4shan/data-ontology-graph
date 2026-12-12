"""Snapshot information, dataset lookup, and entity-definition lookup (system design 2.3.1–2.4.4)."""

import re

import pytest
from pydantic import ValidationError

from data_ontology_graph.model import derivation
from data_ontology_graph.service.contracts import SearchRequest
from data_ontology_graph.service.read import GraphReadService
from data_ontology_graph.service.tables import to_records
from testkit.records import by_id


def test_service_initialization_and_membership_lookup_do_not_construct_pairs(
    lending_snapshot, monkeypatch
) -> None:
    def unexpected_pair(*args, **kwargs):
        pytest.fail("service startup and membership inspection must not construct pairs")

    with monkeypatch.context() as guard:
        guard.setattr(derivation, "JoinRelationship", unexpected_pair)
        service = GraphReadService(lending_snapshot)
        assert service.snapshot_info().entity_definition_count == 10
        assert service.get_dataset("sqlite:lending.account").node_id == "sqlite:lending.account"
        assert service.get_entity_definitions("account_identity").entity_definitions
        assert service.search(SearchRequest(query="account", kind=["identity"])).groups
        assert len(service.index.directed_edges["sqlite:lending.account"]) == 4

    keys = service.index.memberships.by_identity["account_identity"]
    edge_id = service.index.memberships.edge_id(keys[0], keys[1])
    first = service.get_relationship(edge_id)
    assert first.edge_id == edge_id
    memberships = service.index.memberships
    assert memberships.relationship(edge_id) is not memberships.relationship(edge_id)
    assert not hasattr(memberships, "__iter__") and not hasattr(memberships, "__getitem__")


def test_snapshot_info_names_api_version_build_second_and_entity_link_count(
    lending_service, stated_service
) -> None:
    info = lending_service.snapshot_info().model_dump()
    assert set(info) == {
        "api_version",
        "version",
        "node_count",
        "entity_definition_count",
        "identity_count",
        "entity_relationship_count",
        "entity_link_count",
    }
    assert info["api_version"] == "1"
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", info["version"])

    stated_info = stated_service.snapshot_info()
    assert stated_info.entity_relationship_count == 6
    assert stated_info.entity_link_count == 7


def test_identity_and_dataset_lookup_expose_phase1_model(lending_service) -> None:
    service = lending_service
    identity = service.get_entity_definitions("customer_identity")
    assert identity.detail_omitted is False
    definitions = to_records(identity.entity_definitions)
    assert definitions
    assert set(by_id(identity.datasets, "node_id")) == {item["node_id"] for item in definitions}
    assert {item["node_id"] for item in definitions} >= {
        "sqlite:lending.customer",
        "sqlite:lending.account_holder",
    }

    dataset = service.get_dataset("sqlite:lending.account")
    assert dataset.detail == "standard"
    assert dataset.detail_omitted is False
    assert dataset.qualified_name == "lending.main.account"
    assert dataset.accessor["kind"] == "sqlite"
    assert dataset.accessor["endpoint"] == "/srv/fixtures/lending.sqlite"
    assert dataset.accessor["labels"] == {}
    assert dataset.accessor["properties"]["schema"] == "main"
    assert dataset.accessor["properties"]["object"] == "account"
    assert dataset.entity_definitions
    assert "display_name" not in dataset.model_dump(mode="json")


def test_identity_definitions_filter_by_universe(lending_service) -> None:
    service = lending_service
    region = service.get_entity_definitions("region_identity")
    assert [item["node_id"] for item in to_records(region.entity_definitions)] == [
        "sqlite:lending.account",
        "sqlite:lending.customer",
        "sqlite:lending.region",
    ]
    assert region.detail_omitted is False

    complete = service.get_entity_definitions("region_identity", entity_universe=["complete"])
    assert [item["node_id"] for item in to_records(complete.entity_definitions)] == [
        "sqlite:lending.region",
    ]
    assert complete.detail_omitted is False

    empty = service.get_entity_definitions("loan_identity", entity_universe=["complete"])
    assert to_records(empty.entity_definitions) == [] and to_records(empty.datasets) == []
    with pytest.raises(ValidationError):
        service.get_entity_definitions("region_identity", entity_universe=[])


def test_detail_responses_expose_unknown_claims(example_service) -> None:
    service = example_service

    identity = service.get_entity_definitions("customer_identity")
    assert identity.description == "Unknown"
    assert [item["unknown_fields"] for item in to_records(identity.entity_definitions)] == [
        ["total"],
        [],
    ]

    dataset = service.get_dataset("dataset_b")
    assert dataset.grain == "unknown"
    assert dataset.unknown_fields == ["grain"]
    assert dataset.entity_definitions[0]["entity_universe"] == "complete"

    known = service.get_dataset("dataset_a")
    assert known.unknown_fields == []
    assert "unknown_fields" not in known.columns[2]


def test_get_dataset_filtering_and_per_section_threshold_collapse(lending_snapshot) -> None:
    node_id = "sqlite:lending.account"
    service = GraphReadService(lending_snapshot)

    default = service.get_dataset(node_id).model_dump(mode="json")
    assert default["detail"] == "standard"
    assert default["filtered"] is False
    assert default["detail_omitted"] is False
    assert default["column_count"] == len(default["columns"])
    assert default["entity_definition_count"] == len(default["entity_definitions"])
    assert "column_summary" not in default and "entity_definition_summary" not in default

    with pytest.raises(ValidationError, match="essential"):
        service.get_dataset(node_id, detail="essential")  # type: ignore[arg-type]

    # column_names filters columns while preserving definitions (both fit threshold)
    by_names = service.get_dataset(
        node_id, column_names=["account_id", "nonexistent_col"]
    ).model_dump(mode="json")
    assert by_names["filtered"] is True
    assert [col["name"] for col in by_names["columns"]] == ["account_id"]
    assert "description" in by_names["columns"][0]
    assert len(by_names["entity_definitions"]) == default["entity_definition_count"]

    # column_query matches column name case-insensitively, NOT description text
    by_query = service.get_dataset(node_id, column_query="REGION").model_dump(mode="json")
    assert [col["name"] for col in by_query["columns"]] == ["region_id"]
    by_desc_text = service.get_dataset(node_id, column_query="opening branch").model_dump(mode="json")
    assert by_desc_text["columns"] == []

    # Union of column_names and column_query
    combined = service.get_dataset(
        node_id, column_names=["account_id"], column_query="region"
    ).model_dump(mode="json")
    assert [col["name"] for col in combined["columns"]] == ["account_id", "region_id"]

    # identity_ids filters entity_definitions
    by_identity = service.get_dataset(node_id, identity_ids=["region_identity"]).model_dump(mode="json")
    assert by_identity["filtered"] is True
    assert [d["identity_id"] for d in by_identity["entity_definitions"]] == ["region_identity"]

    # Threshold collapse: with dataset_item_threshold=2 (account has 4 cols + 2 defs = 6 > 2)
    tight = GraphReadService(lending_snapshot, dataset_item_threshold=2)

    # Unfiltered standard collapses BOTH sections
    collapsed = tight.get_dataset(node_id).model_dump(mode="json")
    assert collapsed["detail_omitted"] is True
    assert collapsed["threshold"] == 2
    assert "columns" not in collapsed and "entity_definitions" not in collapsed
    assert collapsed["column_summary"] == [col["name"] for col in default["columns"]]
    assert collapsed["entity_definition_summary"] == [
        [d["identity_id"], d["dataset_columns"]] for d in default["entity_definitions"]
    ]

    # Filtering ONLY identity_ids (1 def <= 2, while 4 cols > 2) collapses only columns!
    def_only = tight.get_dataset(node_id, identity_ids=["region_identity"]).model_dump(mode="json")
    assert def_only["detail_omitted"] is True
    assert "columns" not in def_only
    assert def_only["column_summary"] == [col["name"] for col in default["columns"]]
    assert "entity_definition_summary" not in def_only
    assert [d["identity_id"] for d in def_only["entity_definitions"]] == ["region_identity"]

    # Filtering ONLY column_names (1 col <= 2, 2 defs -> 1+2=3 > 2) collapses only entity_definitions!
    col_only = tight.get_dataset(node_id, column_names=["account_id"]).model_dump(mode="json")
    assert col_only["detail_omitted"] is True
    assert [col["name"] for col in col_only["columns"]] == ["account_id"]
    assert "column_summary" not in col_only
    assert "entity_definitions" not in col_only
    assert col_only["entity_definition_summary"] == [
        [d["identity_id"], d["dataset_columns"]] for d in default["entity_definitions"]
    ]

    # Filtering BOTH so total <= threshold returns full detail for both!
    both_fit = tight.get_dataset(
        node_id, column_names=["account_id"], identity_ids=["region_identity"]
    ).model_dump(mode="json")
    assert both_fit["detail_omitted"] is False
    assert [col["name"] for col in both_fit["columns"]] == ["account_id"]
    assert [d["identity_id"] for d in both_fit["entity_definitions"]] == ["region_identity"]

    # M7: Filtering BOTH when one filtered section fits <= threshold and the other overflows (> threshold)
    # preserves full detail on the fitting section and collapses only the overflowing section!
    three_cols = [col["name"] for col in default["columns"][:3]]
    both_one_fits = tight.get_dataset(
        node_id,
        column_names=three_cols,  # 3 > 2 (overflows)
        identity_ids=["region_identity"],  # 1 <= 2 (fits)
    ).model_dump(mode="json")
    assert both_one_fits["detail_omitted"] is True
    assert "columns" not in both_one_fits
    assert both_one_fits["column_summary"] == three_cols
    assert "entity_definition_summary" not in both_one_fits
    assert [d["identity_id"] for d in both_one_fits["entity_definitions"]] == ["region_identity"]

    # L9: whitespace-only column_names item is rejected
    with pytest.raises(ValidationError):
        service.get_dataset(node_id, column_names=["   "])

    # detail="full" returns everything on node_id without bound
    full = tight.get_dataset(node_id, detail="full").model_dump(mode="json")
    assert full["detail_omitted"] is False
    assert len(full["columns"]) == full["column_count"]
    assert len(full["entity_definitions"]) == full["entity_definition_count"]

    # Registered identity not defined on this dataset returns empty list
    absent_identity = service.get_dataset(node_id, identity_ids=["loan_identity"]).model_dump(mode="json")
    assert absent_identity["entity_definitions"] == []

    # Unknown logical entity raises KeyError
    with pytest.raises(KeyError, match="unknown identity"):
        service.get_dataset(node_id, identity_ids=["missing_identity"])
