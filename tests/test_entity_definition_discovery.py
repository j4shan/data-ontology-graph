from threading import Event

import pytest

from data_ontology_graph.query.entity_definitions import EntityDefinitionDiscovery
from data_ontology_graph.query.entity_paths import RequestCancelledError
from data_ontology_graph.service.tables import to_records
from testkit.builders import EMPLOYEE, TENANT, WAREHOUSE, fanout_service, with_roles


def call(s, **params):
    return s.get_entity_definitions(TENANT, **params).model_dump(mode="json")


def test_overflow_summary_lists_every_qualifying_dataset_with_qualifying_count():
    s = with_roles(210)
    result = call(s)
    assert result["detail_omitted"] is True
    assert result["threshold"] == 200
    assert result["snapshot"]
    assert result["dataset_count"] == 211
    assert result["primary_definition_count"] == 212
    assert result["qualifying_definition_count"] == 212
    assert "datasets" not in result and "entity_definitions" not in result
    summary = result["summary"]
    assert len(summary) == 211
    assert sum(count for _, count in summary) == result["qualifying_definition_count"]
    assert summary[0] == ["fanout:n0000", 2]
    assert [node_id for node_id, _ in summary] == sorted(node_id for node_id, _ in summary)


def test_threshold_counts_qualifying_definitions_and_narrows_with_targets():
    s_fit = with_roles(3, entity_definition_threshold=5)
    assert call(s_fit)["detail_omitted"] is False
    s_over = with_roles(3, entity_definition_threshold=4)
    assert call(s_over)["detail_omitted"] is True

    # Narrowing with target_identity_ids reduces qualifying datasets; definitions include target defs
    narrowed = call(s_over, target_identity_ids=[WAREHOUSE], response_format="records")
    # n0000 has 2 tenant + 1 warehouse = 3 defs; n0003 does not exist (size=3 => n0000, n0001, n0002)
    assert narrowed["dataset_count"] == 1
    assert narrowed["qualifying_definition_count"] == 3
    assert narrowed["detail_omitted"] is False
    assert [d["node_id"] for d in narrowed["datasets"]] == ["fanout:n0000"]


def test_and_filters_recount_all_matching_datasets_and_keep_target_definitions():
    s = fanout_service()
    both = call(s, target_identity_ids=[WAREHOUSE, EMPLOYEE, EMPLOYEE], response_format="records")
    # 35 datasets each have 1 tenant + 1 warehouse + 1 employee (+1 extra manager_id on n0000) = 106 defs <= 200
    assert both["detail_omitted"] is False
    assert both["dataset_count"] == both["primary_definition_count"] == 35
    assert both["qualifying_definition_count"] == 106
    assert both["target_identity_ids"] == sorted([EMPLOYEE, WAREHOUSE])

    outside = call(s, target_identity_ids=["kind_29"], response_format="records")
    assert outside["detail_omitted"] is False and outside["dataset_count"] == 1
    assert [node["node_id"] for node in outside["datasets"]] == ["fanout:n0029"]
    assert {item["identity_id"] for item in outside["entity_definitions"]} == {TENANT, "kind_29"}


def test_multiple_targets_deduplicate_cleanly():
    s = with_roles()
    targets = [EMPLOYEE, WAREHOUSE, "kind_00", "channel"]
    result = call(s, target_identity_ids=targets + [EMPLOYEE], response_format="records")
    assert result["target_identity_ids"] == sorted(targets)
    assert result["dataset_count"] == 1 and result["primary_definition_count"] == 2
    assert {item["identity_id"] for item in result["entity_definitions"]} == {TENANT, *targets}
    assert len(result["entity_definitions"]) == 7


def test_universe_filter_applies_only_to_primary_definitions():
    s = with_roles()
    result = call(
        s, entity_universe=["complete"], target_identity_ids=[EMPLOYEE], response_format="records"
    )
    assert result["dataset_count"] == result["primary_definition_count"] == 1
    assert [(d["identity_id"], d["dataset_columns"]) for d in result["entity_definitions"]] == [
        (EMPLOYEE, [EMPLOYEE]),
        (EMPLOYEE, ["manager_id"]),
        (TENANT, ["tenant_alias"]),
    ]
    # Asking for the primary again as a target must not reintroduce disqualified primary roles.
    repeated = call(
        s,
        entity_universe=["complete"],
        target_identity_ids=[TENANT, EMPLOYEE],
        response_format="records",
    )
    assert repeated["entity_definitions"] == result["entity_definitions"]


@pytest.mark.parametrize("target", ["unused", "source_only"])
def test_known_empty_intersections_have_zero_counts(target):
    s = fanout_service()
    result = call(s, target_identity_ids=[EMPLOYEE, target])
    assert result["detail_omitted"] is False
    assert result["dataset_count"] == result["primary_definition_count"] == 0
    assert result["qualifying_definition_count"] == 0
    assert to_records(result["datasets"]) == to_records(result["entity_definitions"]) == []

    empty = s.get_entity_definitions("unused")
    assert empty.dataset_count == empty.primary_definition_count == 0


def test_entity_discovery_honors_cancellation():
    event = Event()
    event.set()
    with pytest.raises(RequestCancelledError, match="cancelled"):
        fanout_service().get_entity_definitions(TENANT, cancel_event=event)


def test_cancellation_during_discovery_never_returns_partial_definitions(monkeypatch):
    event = Event()
    original = EntityDefinitionDiscovery.all_ordinals

    def cancel(self, *args):
        event.set()
        return original(self, *args)

    monkeypatch.setattr(EntityDefinitionDiscovery, "all_ordinals", cancel)
    with pytest.raises(RequestCancelledError, match="cancelled"):
        with_roles(5).get_entity_definitions(TENANT, cancel_event=event)
