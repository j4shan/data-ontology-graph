from pathlib import Path

import pytest
import yaml

from data_ontology_graph.builder import build_snapshot_from_yaml
from data_ontology_graph.service.read import GraphReadService
from testkit import LENDING
from testkit.builders import definition
from testkit.records import dataset_edges


COLUMNS = {"region_id": "region of the opening branch", "plant_id": "", "item_id": "the item"}


@pytest.mark.parametrize(
    ("expression", "columns", "expected"),
    [
        ("opening-branch region", ["region_id"], "opening-branch region"),
        (None, ["region_id"], "region of the opening branch"),
        ("upper(region_id)", ["region_id"], "upper(region_id)"),
        (None, ["item_id", "plant_id"], None),
        (None, ["plant_id"], None),
        ("planning slot", ["item_id", "plant_id"], "planning slot"),
    ],
    ids=[
        "expression wins",
        "single column falls back to column description",
        "expression text preserved verbatim",
        "composite key without expression returns None",
        "empty column description returns None",
        "composite key with expression",
    ],
)
def test_role_description_rule(expression, columns, expected) -> None:
    defn = definition(columns, expression=expression)
    assert defn.role_description(COLUMNS) == expected


def _service(tmp_path: Path, expression: str | None = None) -> GraphReadService:
    payload = yaml.safe_load(LENDING.read_text(encoding="utf-8"))
    if expression is not None:
        account = next(node for node in payload["nodes"] if node["node_id"] == "sqlite:lending.account")
        region = next(
            d for d in account["entity_definitions"] if d["identity_id"] == "region_identity"
        )
        region["expression"] = expression
    source = tmp_path / "catalog.yaml"
    source.write_text(yaml.safe_dump(payload), encoding="utf-8")
    snapshot, _ = build_snapshot_from_yaml(source)
    return GraphReadService(snapshot)


def _full_definitions(response) -> list[dict]:
    return [
        {"node_id": dataset["node_id"], **d}
        for dataset in response.datasets
        for d in dataset["entity_definitions"]
    ]


def _region_edge(response) -> dict:
    [region] = [d for d in response.datasets if d["node_id"] == "sqlite:lending.region"]
    return next(
        edge
        for edge in dataset_edges(region, response.edge_fields)
        if edge["to_node_id"] == "sqlite:lending.account"
    )


def _region_definition(records: list[dict]) -> dict:
    return next(
        record
        for record in records
        if record["node_id"] == "sqlite:lending.account"
        and record["identity_id"] == "region_identity"
    )


def test_service_edges_use_column_description_when_expression_is_absent(tmp_path: Path) -> None:
    service = _service(tmp_path)
    edges = service.get_dataset_edges(
        "sqlite:lending.region",
        response_format="records",
        detail="full",
        target_identity_ids=["account_identity"],
    )
    defn = _region_definition(_full_definitions(edges))
    assert defn["expression"] is None
    assert _region_edge(edges)["to_description"] == "region of the opening branch"


def test_an_authored_expression_wins_everywhere(tmp_path: Path) -> None:
    service = _service(tmp_path, "the region of the branch where the account was opened")
    detail = [
        {"node_id": "sqlite:lending.account", **record}
        for record in service.get_dataset("sqlite:lending.account").entity_definitions
    ]
    edges = service.get_dataset_edges(
        "sqlite:lending.region",
        response_format="records",
        detail="full",
        target_identity_ids=["account_identity"],
    )
    identity = service.get_entity_definitions("region_identity", response_format="records")
    assert _region_edge(edges)["to_description"].startswith("the region of the branch")
    for records in (detail, _full_definitions(edges), identity.entity_definitions):
        defn = _region_definition(records)
        assert defn["expression"].startswith("the region of the branch")
