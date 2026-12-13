"""Certified, stated entity links at one logical entity (system design 2.3.12)."""

from threading import Event

import pytest
from pydantic import ValidationError

from data_ontology_graph.model.enums import MatchExistence, Multiplicity
from data_ontology_graph.model.snapshot import GraphSnapshot
from data_ontology_graph.query.entity_paths import RequestCancelledError
from data_ontology_graph.service.contracts import EntityLinksRequest
from data_ontology_graph.service.read import GraphReadService
from testkit import STATED, snapshot_of
from testkit.builders import same_dataset_service
from testkit.rpc import dispatch


def call_links(service: GraphReadService, identity_id: str, **kwargs):
    return service.get_entity_links(EntityLinksRequest(identity_id=identity_id, **kwargs))


def test_snapshot_info_counts_pairs_and_entity_links(stated_service) -> None:
    info = stated_service.snapshot_info()
    assert info.entity_relationship_count == 6
    assert info.entity_link_count == 7


def test_only_stated_links_are_returned_and_grouped_by_related_entity(stated_service) -> None:
    # impression_identity and hashed_id_identity share stated:ads.fact_click,
    # but have NO stated link — so hashed_id_identity must NOT appear!
    response = call_links(stated_service, "impression_identity")
    assert response.name == "Impression"
    assert response.detail == "standard"
    assert response.detail_omitted is False
    assert response.related_entity_count == 2
    assert response.link_count == 2
    assert [(g.identity_id, g.name, g.link_count) for g in response.groups] == [
        ("campaign_identity", "Campaign", 1),
        ("click_identity", "Click", 1),
    ]
    camp_link = response.groups[0].links[0]
    assert camp_link.reading == "reverse"
    assert camp_link.relation == "owns"
    assert camp_link.reversed_relation is True
    assert camp_link.multiplicity is Multiplicity.MANY_TO_ONE
    assert camp_link.match_existence is MatchExistence.ALWAYS
    assert camp_link.reverse_match_existence is MatchExistence.OPTIONAL
    assert "pivots" not in camp_link.model_dump(mode="json")


def test_multi_link_pair_and_condition_filtering(stated_service) -> None:
    # calendar_day_identity <-> order_identity has 2 links, both authored reverse=True (order -> calendar_day)
    from_order = call_links(stated_service, "order_identity")
    assert from_order.related_entity_count == 1
    assert from_order.link_count == 2
    [group] = from_order.groups
    assert group.identity_id == "calendar_day_identity"
    assert group.link_count == 2
    assert [
        (item.relation, item.reading, item.reversed_relation, item.condition, item.multiplicity)
        for item in group.links
    ] == [
        ("is placed on", "reverse", False, None, Multiplicity.MANY_TO_ONE),
        ("is shipped on", "reverse", False, "the order has shipped", Multiplicity.MANY_TO_ONE),
    ]

    # Forward reading from calendar_day_identity mirrors multiplicity and sets reversed_relation=True
    from_day = call_links(stated_service, "calendar_day_identity")
    assert [
        (item.relation, item.reading, item.reversed_relation, item.multiplicity)
        for item in from_day.groups[0].links
    ] == [
        ("is placed on", "forward", True, Multiplicity.ONE_TO_MANY),
        ("is shipped on", "forward", True, Multiplicity.ONE_TO_MANY),
    ]

    # condition="none" keeps only unconditional links
    uncond = call_links(stated_service, "order_identity", condition="none")
    assert uncond.link_count == 1
    assert [item.relation for item in uncond.groups[0].links] == ["is placed on"]


def test_self_pair_tests_both_readings_independently_and_counts_link_once(stated_service) -> None:
    both = call_links(stated_service, "employee_identity")
    assert both.related_entity_count == 1
    assert both.link_count == 1
    [group] = both.groups
    assert group.identity_id == "employee_identity"
    assert group.link_count == 1
    assert len(group.links) == 2
    fwd, rev = group.links
    assert (fwd.reading, fwd.reversed_relation, fwd.from_label, fwd.to_label) == (
        "forward",
        False,
        "reporting employee",
        "manager",
    )
    assert (fwd.multiplicity, fwd.match_existence, fwd.reverse_match_existence) == (
        Multiplicity.MANY_TO_ONE,
        MatchExistence.UNKNOWN,
        MatchExistence.OPTIONAL,
    )
    assert fwd.unknown_fields == ["match_existence"]
    assert (rev.reading, rev.reversed_relation, rev.from_label, rev.to_label) == (
        "reverse",
        True,
        "manager",
        "reporting employee",
    )
    assert (rev.multiplicity, rev.match_existence, rev.reverse_match_existence) == (
        Multiplicity.ONE_TO_MANY,
        MatchExistence.OPTIONAL,
        MatchExistence.UNKNOWN,
    )
    assert rev.unknown_fields == ["reverse_match_existence"]

    # Filtering multiplicity=["many:1"] keeps only the forward reading
    only_fwd = call_links(stated_service, "employee_identity", multiplicity=["many:1"])
    assert only_fwd.link_count == 1
    assert [item.reading for item in only_fwd.groups[0].links] == ["forward"]

    # Filtering multiplicity=["1:many"] keeps only the reverse reading
    only_rev = call_links(stated_service, "employee_identity", multiplicity=["1:many"])
    assert only_rev.link_count == 1
    assert [item.reading for item in only_rev.groups[0].links] == ["reverse"]

    # Filtering match_existence=["optional"] keeps only the reverse reading (manager -> employee is optional)
    only_opt = call_links(stated_service, "employee_identity", match_existence=["optional"])
    assert [item.reading for item in only_opt.groups[0].links] == ["reverse"]


def test_full_detail_requires_target_selector_and_hydrates_reading_oriented_pivots(
    stated_service, tmp_path
) -> None:
    with pytest.raises(ValidationError, match="target_identity_ids"):
        call_links(stated_service, "click_identity", detail="full")

    # Distinct pair: forward (click -> impression) vs reverse (impression -> click)
    fwd = call_links(
        stated_service,
        "click_identity",
        detail="full",
        target_identity_ids=["impression_identity"],
    )
    fwd_pivot = fwd.groups[0].links[0].pivots[0]
    assert fwd_pivot.node_id == "stated:ads.fact_click"
    assert fwd_pivot.from_definition.dataset_columns == ["click_id"]
    assert fwd_pivot.to_definition.dataset_columns == ["impression_id"]

    rev = call_links(
        stated_service,
        "impression_identity",
        detail="full",
        target_identity_ids=["click_identity"],
    )
    rev_pivot = rev.groups[0].links[0].pivots[0]
    assert rev_pivot.node_id == "stated:ads.fact_click"
    assert rev_pivot.from_definition.dataset_columns == ["impression_id"]
    assert rev_pivot.to_definition.dataset_columns == ["click_id"]
    assert rev_pivot.from_definition.id == fwd_pivot.to_definition.id
    assert rev_pivot.to_definition.id == fwd_pivot.from_definition.id

    # Self pair with stated pivot: forward vs reverse readings orient pivot definitions accordingly!
    dev_service = same_dataset_service(tmp_path)
    self_full = call_links(
        dev_service, "device", detail="full", target_identity_ids=["device"]
    )
    self_fwd, self_rev = self_full.groups[0].links
    assert self_fwd.pivots[0].from_definition.dataset_columns == ["device_a"]
    assert self_fwd.pivots[0].to_definition.dataset_columns == ["device_b"]
    assert self_rev.pivots[0].from_definition.dataset_columns == ["device_b"]
    assert self_rev.pivots[0].to_definition.dataset_columns == ["device_a"]


def test_threshold_collapse_and_full_drilldown() -> None:
    snapshot = snapshot_of(STATED)
    tight = GraphReadService(snapshot, entity_link_threshold=1)

    # order_identity has 2 links to calendar_day_identity (> 1) -> collapses at standard
    collapsed = call_links(tight, "order_identity").model_dump(mode="json")
    assert collapsed["detail_omitted"] is True
    assert collapsed["threshold"] == 1
    assert collapsed["related_entity_count"] == 1
    assert collapsed["link_count"] == 2
    assert collapsed["summary"] == [["calendar_day_identity", 2]]
    assert "groups" not in collapsed

    # Even selecting target_identity_ids at standard still exceeds threshold=1 -> must use detail="full"
    still_collapsed = call_links(
        tight, "order_identity", target_identity_ids=["calendar_day_identity"]
    )
    assert still_collapsed.detail_omitted is True

    full = call_links(
        tight, "order_identity", detail="full", target_identity_ids=["calendar_day_identity"]
    )
    assert full.detail_omitted is False
    assert len(full.groups[0].links) == 2

    # Self-pair with 1 link (2 readings) has link_count == 1 <= threshold=1 -> does NOT collapse!
    self_resp = call_links(tight, "employee_identity")
    assert self_resp.detail_omitted is False
    assert self_resp.link_count == 1
    assert len(self_resp.groups[0].links) == 2


def test_empty_links_filters_errors_and_json_rpc(stated_service) -> None:
    snapshot = snapshot_of(STATED)
    empty_snap = GraphSnapshot.model_validate({**snapshot.model_dump(), "entity_relationships": []})
    empty_resp = call_links(GraphReadService(empty_snap), "order_identity")
    assert empty_resp.related_entity_count == 0
    assert empty_resp.link_count == 0
    assert empty_resp.groups == []

    # target_identity_ids & avoid_identity_ids
    filtered = call_links(
        stated_service,
        "impression_identity",
        target_identity_ids=["click_identity", "campaign_identity", "click_identity"],
    )
    assert [g.identity_id for g in filtered.groups] == ["campaign_identity", "click_identity"]

    avoided = call_links(
        stated_service, "impression_identity", avoid_identity_ids=["campaign_identity"]
    )
    assert [g.identity_id for g in avoided.groups] == ["click_identity"]

    none_linked = call_links(
        stated_service, "impression_identity", target_identity_ids=["employee_identity"]
    )
    assert none_linked.link_count == 0 and none_linked.groups == []

    with pytest.raises(KeyError, match="unknown identity"):
        call_links(stated_service, "impression_identity", target_identity_ids=["missing"])
    with pytest.raises(ValidationError, match="disjoint"):
        call_links(
            stated_service,
            "impression_identity",
            target_identity_ids=["click_identity"],
            avoid_identity_ids=["click_identity"],
        )

    # JSON-RPC dispatch
    rpc = dispatch(stated_service, "graph.get_entity_links", {"identity_id": "click_identity"})
    assert [g["identity_id"] for g in rpc["result"]["groups"]] == [
        "hashed_id_identity",
        "impression_identity",
    ]
    assert rpc["result"]["groups"][1]["links"][0]["multiplicity"] == "many:1"

    # Cancellation raises RequestCancelledError
    cancelled = Event()
    cancelled.set()
    with pytest.raises(RequestCancelledError):
        stated_service.get_entity_links(EntityLinksRequest(identity_id="click_identity"), cancelled)

    # L2: target_identity_ids and avoid_identity_ids enforce <= 50 after deduplication
    assert EntityLinksRequest(
        identity_id="click_identity",
        target_identity_ids=["impression_identity"] * 55,
    ).target_identity_ids == ["impression_identity"]
    assert EntityLinksRequest(
        identity_id="click_identity",
        avoid_identity_ids=["campaign_identity"] * 55,
    ).avoid_identity_ids == ["campaign_identity"]
    with pytest.raises(ValidationError, match="at most 50 distinct"):
        EntityLinksRequest(
            identity_id="click_identity",
            target_identity_ids=[f"e_{i}" for i in range(51)],
        )
    with pytest.raises(ValidationError, match="at most 50 distinct"):
        EntityLinksRequest(
            identity_id="click_identity",
            avoid_identity_ids=[f"e_{i}" for i in range(51)],
        )
