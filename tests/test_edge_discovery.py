from threading import Event

import pytest
from pydantic import ValidationError

from data_ontology_graph.model.dataset import ColumnMetadata, EntityDefinition
from data_ontology_graph.model.enums import EntityUniverse
from data_ontology_graph.model.snapshot import GraphSnapshot
from data_ontology_graph.query.entity_paths import RequestCancelledError
from data_ontology_graph.service.read import GraphReadService
from data_ontology_graph.service.tables import to_records
from testkit.builders import EMPLOYEE, SEED, TENANT, WAREHOUSE, fanout_service, role
from testkit.records import dataset_edges


def call(s, **params):
    return s.get_dataset_edges(SEED, identity_id=TENANT, **params).model_dump(mode="json")


def test_overflow_summary_lists_every_target_entity_with_no_top20_cut():
    s = fanout_service()
    result = call(s)
    assert result["detail_omitted"] is True
    assert result["threshold"] == 200
    assert result["edge_count"] == 210
    assert result["fan_out_count"] == 210
    assert "datasets" not in result and "edge_fields" not in result
    summary = result["summary"]
    # All 33 target logical entities are listed (no top-20 cut!)
    assert len(summary) == 33
    assert summary[:3] == [
        [TENANT, 210, 210],
        [EMPLOYEE, 106, 105],
        [WAREHOUSE, 70, 70],
    ]
    assert [row[0] for row in summary[3:]] == [f"kind_{i:02}" for i in range(30)]
    assert all(row[0] != "source_only" for row in summary)


def test_fixed_server_threshold_switches_strictly_above_edge_count():
    s_fit = fanout_service(4, dataset_edge_threshold=4)
    assert call(s_fit)["detail_omitted"] is False
    s_over = fanout_service(4, dataset_edge_threshold=3)
    assert call(s_over)["detail_omitted"] is True
    # detail="full" with a selector bypasses the server threshold
    full = call(s_over, detail="full", from_dataset_columns=[TENANT])
    assert full["detail_omitted"] is False
    assert full["edge_count"] == 4


def test_full_detail_requires_a_selector():
    s = fanout_service(4)
    with pytest.raises(ValidationError, match="requires a selector"):
        s.get_dataset_edges(SEED, detail="full")
    with pytest.raises(ValidationError, match="requires a selector"):
        s.get_dataset_edges(SEED, identity_id=TENANT, detail="full")
    # Valid with target_identity_ids or with identity_id + from_dataset_columns
    assert s.get_dataset_edges(SEED, target_identity_ids=[EMPLOYEE], detail="full").detail_omitted is False
    assert (
        s.get_dataset_edges(
            SEED, identity_id=TENANT, from_dataset_columns=[TENANT], detail="full"
        ).detail_omitted
        is False
    )


def test_refinement_preserves_source_scope_and_uses_and_semantics():
    s = fanout_service()
    one = call(s, target_identity_ids=[EMPLOYEE])
    assert one["detail_omitted"] is False
    assert one["fan_out_count"] == 105
    assert one["edge_count"] == 105

    both = call(s, target_identity_ids=[WAREHOUSE, EMPLOYEE, EMPLOYEE])
    assert both["detail_omitted"] is False
    assert both["fan_out_count"] == 35
    assert both["target_identity_ids"] == sorted([EMPLOYEE, WAREHOUSE])
    assert both["identity_id"] == TENANT

    # Targets outside the top 20 work directly
    outside = call(s, target_identity_ids=["kind_29"])
    assert outside["detail_omitted"] is False and outside["fan_out_count"] == 1
    assert [d["node_id"] for d in to_records(outside["datasets"])] == [SEED, "fanout:n0029"]


def test_repeated_source_roles_and_same_dataset_edges():
    snapshot = fanout_service(3).index.snapshot
    seed = next(node for node in snapshot.nodes if node.node_id == SEED)
    seed.columns.append(ColumnMetadata(name="tenant_alias"))
    seed.entity_definitions.append(role(TENANT, "tenant_alias"))
    s = GraphReadService(GraphSnapshot.model_validate(snapshot.model_dump()))

    result = call(s, response_format="records")
    assert result["detail_omitted"] is False
    assert result["fan_out_count"] == 3
    assert result["edge_count"] == 8
    edges = dataset_edges(result["datasets"][0], result["edge_fields"])
    assert len(edges) == 8
    assert len([e for e in edges if e["to_node_id"] == SEED]) == 2
    assert {tuple(e["from_dataset_columns"]) for e in edges} == {(TENANT,), ("tenant_alias",)}

    # A target filter absent from the seed also removes same-dataset relationships.
    filtered = call(s, response_format="records", target_identity_ids=[EMPLOYEE])
    assert filtered["fan_out_count"] == 2
    assert all(
        edge["to_node_id"] != SEED
        for edge in dataset_edges(filtered["datasets"][0], filtered["edge_fields"])
    )


def test_same_dataset_only_overflow_produces_nonempty_summary():
    snapshot = fanout_service(0).index.snapshot
    seed = next(node for node in snapshot.nodes if node.node_id == SEED)
    seed.columns.extend([ColumnMetadata(name="t2"), ColumnMetadata(name="t3")])
    seed.entity_definitions.extend([role(TENANT, "t2"), role(TENANT, "t3")])
    # 3 tenant definitions on seed => 6 same-dataset directed edges, 0 other connected datasets
    s = GraphReadService(GraphSnapshot.model_validate(snapshot.model_dump()), dataset_edge_threshold=4)
    collapsed = call(s)
    assert collapsed["detail_omitted"] is True
    assert collapsed["edge_count"] == 6
    assert collapsed["fan_out_count"] == 0
    assert collapsed["summary"]  # includes seed's entities rather than being empty


@pytest.mark.parametrize("target", ["unused", "source_only"])
def test_empty_results_are_not_confused_with_unknown_identities(target):
    s = fanout_service()
    detailed = call(s, target_identity_ids=[target])
    assert detailed["detail_omitted"] is False
    assert detailed["fan_out_count"] == 0 and detailed["edge_count"] == 0
    assert [d["node_id"] for d in to_records(detailed["datasets"])] == [SEED]


def test_from_dataset_columns_echoed_in_column_position_order():
    """M9: get_dataset_edges echoes from_dataset_columns in ascending column-position order."""
    snapshot = fanout_service(2).index.snapshot
    seed = next(node for node in snapshot.nodes if node.node_id == SEED)
    seed.columns.extend([ColumnMetadata(name="comp_first"), ColumnMetadata(name="comp_second")])
    seed.entity_definitions.append(
        EntityDefinition(
            identity_id=EMPLOYEE,
            dataset_columns=["comp_first", "comp_second"],
            entity_universe=EntityUniverse.PARTIAL,
            unique=False,
            total=True,
            conforms=True,
        )
    )
    s = GraphReadService(GraphSnapshot.model_validate(snapshot.model_dump()))
    resp = s.get_dataset_edges(
        SEED,
        identity_id=EMPLOYEE,
        from_dataset_columns=["comp_second", "comp_first"],
    )
    assert resp.from_dataset_columns == ["comp_first", "comp_second"]


def test_get_dataset_edges_mid_hydration_cancellation():
    """M11: cancellation fired during hydration raises RequestCancelledError."""
    s = fanout_service(10)

    class _CancelAfterEvent(Event):
        def __init__(self, limit: int) -> None:
            super().__init__()
            self._limit = limit
            self._checks = 0

        def is_set(self) -> bool:
            self._checks += 1
            return self._checks >= self._limit

    # Pick a check threshold past discovery into response hydration
    with pytest.raises(RequestCancelledError):
        s.get_dataset_edges(SEED, identity_id=TENANT, cancel_event=_CancelAfterEvent(25))
