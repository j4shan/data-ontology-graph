"""Detail levels, added fields, Phase 1 dataset records, and directed-edge labels (2.4)."""

import json

import pytest
from pydantic import ValidationError

from data_ontology_graph.service.views import definition_label
from testkit.records import decode

PG_EU = "pg-eu:crm.public.customer"


def test_detail_levels_and_added_fields_shape_every_dataset_and_directed_edge(lending_service) -> None:
    service = lending_service
    account = "sqlite:lending.account"

    with pytest.raises(ValidationError, match="essential"):
        service.get_dataset_edges(account, detail="essential")  # type: ignore[arg-type]

    standard = service.get_dataset_edges(account)
    assert standard.datasets.header == [
        "node_id",
        "qualified_name",
        "distance",
        "edge_count",
        "description",
        "accessor.kind",
        "accessor.endpoint",
        "accessor.labels",
        "grain",
        "unknown_fields",
    ]
    assert standard.edge_fields == [
        "edge",
        "multiplicity",
        "match_existence",
        "reverse_multiplicity",
        "reverse_match_existence",
        "from_description",
        "to_description",
        "edge_id",
    ]
    assert standard.columns is None and standard.entity_definitions is None

    full = service.get_dataset_edges(account, detail="full", target_identity_ids=["loan_identity"])
    assert "accessor.properties" in full.datasets.header
    assert full.edge_fields[-2:] == ["annotation", "edge_id"]
    assert full.columns is not None and full.entity_definitions is not None
    assert full.columns.header == ["id", "node_id", "name", "description"]
    assert full.entity_definitions.header == [
        "id",
        "node_id",
        "identity_id",
        "dataset_columns",
        "expression",
        "entity_universe",
        "unique",
        "total",
        "conforms",
        "unknown_fields",
    ]

    added = service.get_dataset_edges(
        account,
        detail="standard",
        fields={"edge": ["identity_id"], "entity_definition": ["unique"]},
    )
    assert added.fields == {"edge": ["identity_id"], "entity_definition": ["unique"]}
    assert added.edge_fields[:2] == ["edge", "identity_id"]
    assert added.entity_definitions.header == [
        "id",
        "node_id",
        "identity_id",
        "dataset_columns",
        "unique",
    ]

    with pytest.raises(ValueError, match="unknown edge fields"):
        service.get_dataset_edges(account, fields={"edge": ["display_name"]})
    with pytest.raises(ValidationError):
        service.get_dataset_edges(account, fields={"relationship": ["edge_id"]})


def test_column_names_holding_a_delimiter_are_quoted() -> None:
    assert definition_label("bank.t", ["a,b", "c"]) == 'bank.t["a,b",c]'
    assert definition_label("bank.t", ["x->y", "[z]", 'q"']) == r'bank.t["x->y","[z]","q\""]'
    for columns in (["a,b", "c"], ["x->y"], ['q"', "r"]):
        label = f'{definition_label("s", ["k"])} -> {definition_label("t", columns)}'
        assert decode(["edge"], [label])["to_dataset_columns"] == columns


def test_node_ids_holding_a_delimiter_are_quoted() -> None:
    assert definition_label("a[b]", ["id"]) == '"a[b]"[id]'
    assert definition_label("sqlite:lending.account", ["id"]) == "sqlite:lending.account[id]"
    for start, end in (("a[b]", "c"), ("x -> y", 'q"'), ("p,q", "r]")):
        label = f'{definition_label(start, ["k"])} -> {definition_label(end, ["m", "n"])}'
        edge = decode(["edge"], [label])
        assert (edge["from_node_id"], edge["to_node_id"]) == (start, end)
        assert (edge["from_dataset_columns"], edge["to_dataset_columns"]) == (["k"], ["m", "n"])


def test_every_response_presents_a_dataset_in_phase1_shape(lending_service) -> None:
    service = lending_service
    account = "sqlite:lending.account"
    edge_id = min(edge.edge_id for edge in service.index.directed_edges[account])
    standard_keys = [
        "node_id",
        "qualified_name",
        "description",
        "accessor",
        "grain",
        "unknown_fields",
    ]
    navigation = service.get_dataset_edges(account, response_format="records").datasets[0]
    identity = service.get_entity_definitions("region_identity", response_format="records").datasets[0]
    relationship = service.get_relationship(edge_id, response_format="records").datasets[0]
    assert list(navigation) == [
        "node_id",
        "qualified_name",
        "distance",
        "edge_count",
        "description",
        "accessor",
        "grain",
        "unknown_fields",
        "edge_groups",
    ]
    assert list(identity) == list(relationship) == standard_keys
    assert "descriptor" not in json.dumps(navigation) + json.dumps(identity)
    assert "display_name" not in json.dumps(navigation) + json.dumps(identity)

    assert service.get_dataset(account).snapshot == service.get_relationship(edge_id).snapshot
    assert service.get_dataset(account).snapshot.version == service.snapshot_info().version

    full_response = service.get_dataset(account, detail="full")
    full = full_response.model_dump(
        mode="json",
        exclude={
            "snapshot",
            "detail",
            "threshold",
            "detail_omitted",
            "column_count",
            "entity_definition_count",
            "filtered",
        },
    )
    full_navigation = service.get_dataset_edges(
        account,
        response_format="records",
        detail="full",
        target_identity_ids=["loan_identity"],
    ).datasets[0]
    assert full == {
        key: value
        for key, value in full_navigation.items()
        if key not in ("distance", "edge_count", "edge_groups")
    }
    assert service.get_entity_definitions("region_identity").datasets.header == [
        "node_id",
        "qualified_name",
        "description",
        "accessor.kind",
        "accessor.endpoint",
        "accessor.labels",
        "grain",
        "unknown_fields",
    ]


def test_detail_levels_add_accessor_properties(open_accessor_service) -> None:
    service = open_accessor_service
    std_headers = [
        name for name in service.get_dataset_edges(PG_EU, detail="standard").datasets.header
        if name.startswith("accessor.")
    ]
    full_headers = [
        name
        for name in service.get_dataset_edges(
            PG_EU,
            detail="full",
            identity_id="customer_identity",
            from_dataset_columns=["customer_id"],
        ).datasets.header
        if name.startswith("accessor.")
    ]
    assert std_headers == ["accessor.kind", "accessor.endpoint", "accessor.labels"]
    assert full_headers == [
        "accessor.kind",
        "accessor.endpoint",
        "accessor.labels",
        "accessor.properties",
    ]
    added = service.get_dataset_edges(
        PG_EU, detail="standard", fields={"dataset": ["accessor.properties"]}
    )
    assert "accessor.properties" in added.datasets.header
