"""Path search across all three Phase 2 methods over stated entity links (2.3.6–2.3.7)."""

from threading import Event

import pytest
from pydantic import ValidationError

from data_ontology_graph.model.dataset import ColumnMetadata, DatasetAccessor, DatasetNode
from data_ontology_graph.model.enums import MatchExistence, Multiplicity, Unknown
from data_ontology_graph.model.intermediary import LogicalIdentity
from data_ontology_graph.model.snapshot import GraphSnapshot
from data_ontology_graph.query.entity_paths import (
    ConnectingSubgraphsQuery,
    IndependentRoutesQuery,
    LinkFilter,
    PathsQuery,
    RequestCancelledError,
    independent_routes_relaxations,
    paths_relaxations,
    search_connecting_subgraphs,
    search_independent_routes,
    search_paths,
)
from data_ontology_graph.service.contracts import (
    FindConnectingSubgraphsRequest,
    FindIndependentRoutesRequest,
    FindPathsRequest,
)
from data_ontology_graph.service.read import GraphReadService
from testkit.builders import same_dataset_service


def _link_service(
    entities: list[str],
    relationships: list[dict],
    **service_kwargs,
) -> GraphReadService:
    """Build a purely logical-layer GraphReadService with stated entity links."""
    identities = [LogicalIdentity(identity_id=e, name=e.upper()) for e in sorted(entities)]
    dummy_node = DatasetNode(
        node_id="dummy",
        qualified_name="dummy.main.t",
        accessor=DatasetAccessor(kind="synthetic", endpoint="test"),
        grain=Unknown.UNKNOWN,
        columns=[ColumnMetadata(name="id")],
        entity_definitions=[],
    )
    snap = GraphSnapshot.model_validate(
        {
            "version": "2026-12-01T00:00:00Z",
            "logical_identities": [i.model_dump() for i in identities],
            "nodes": [dummy_node.model_dump()],
            "entity_relationships": relationships,
        }
    )
    return GraphReadService(snap, **service_kwargs)


def _pair(a: str, b: str, *links: dict) -> dict:
    endpoints = [a, b] if a <= b else [b, a]
    return {"endpoints": endpoints, "links": list(links)}


def _lnk(
    relation: str = "relates to",
    *,
    mult: str = "many:1",
    me: tuple[str, str] = ("always", "optional"),
    reverse: bool = False,
    condition: str | None = None,
    labels: tuple[str, str] | None = None,
) -> dict:
    out: dict = {
        "relation": relation,
        "multiplicity": mult,
        "match_existence": list(me),
    }
    if reverse:
        out["reverse"] = True
    if condition is not None:
        out["condition"] = condition
    if labels is not None:
        out["labels"] = list(labels)
    return out


# ---- 1. find_paths -------------------------------------------------------------------------------


def test_find_paths_uses_stated_links_only_and_rejects_equal_endpoints(stated_service) -> None:
    # campaign -> impression -> click -> hashed_id -> conversion (4 stated steps; no inferred shortcut!)
    res = stated_service.find_paths(
        FindPathsRequest(
            source_identity_id="campaign_identity",
            target_identity_id="conversion_identity",
            max_links=4,
        )
    )
    assert res.total == 1
    assert res.results[0].entities == [
        "campaign_identity",
        "impression_identity",
        "click_identity",
        "hashed_id_identity",
        "conversion_identity",
    ]
    assert res.entity_names["campaign_identity"] == "Campaign"
    assert res.results[0].steps[0].links[0].relation == "owns"
    assert res.results[0].steps[0].links[0].is_best is True

    # max_links=3 returns 0 (even though impression & hashed_id share fact_click!)
    short = stated_service.find_paths(
        FindPathsRequest(
            source_identity_id="campaign_identity",
            target_identity_id="conversion_identity",
            max_links=3,
        )
    )
    assert short.total == 0
    assert ({"max_links": 4}, 1) in [(r.change, r.total) for r in short.relaxations]

    # Equal endpoints rejected with self-link hint
    with pytest.raises(ValidationError, match="get_entity_links"):
        FindPathsRequest(source_identity_id="employee_identity", target_identity_id="employee_identity")


def test_find_paths_multi_link_step_does_not_multiply_results_and_partitions_counts() -> None:
    # A --(3 links)--> B --(2 links)--> C
    service = _link_service(
        ["a", "b", "c"],
        [
            _pair(
                "a",
                "b",
                _lnk("cond m21", mult="many:1", condition="active"),
                _lnk("uncond m2m", mult="many:many"),
                _lnk("uncond 121", mult="1:1"),
            ),
            _pair(
                "b",
                "c",
                _lnk("unk", mult="unknown"),
                _lnk("uncond m21", mult="many:1"),
            ),
        ],
    )
    res = service.find_paths(FindPathsRequest(source_identity_id="a", target_identity_id="c"))
    assert res.total == 1
    step0, step1 = res.results[0].steps
    assert step0.link_count == 3 and step0.excluded_link_count == 0
    assert step1.link_count == 2 and step1.excluded_link_count == 0
    # Best link on step0: 1:1 unconditional (class 0, cond 0) beats cond m21 (class 0, cond 1) & m2m (class 1)
    best0 = [l for l in step0.links if l.is_best]
    assert len(best0) == 1 and best0[0].relation == "uncond 121"
    # Filtering condition="none" excludes cond m21 on step0: link_count=2, excluded_link_count=1
    uncond = service.find_paths(
        FindPathsRequest(source_identity_id="a", target_identity_id="c", condition="none")
    )
    assert uncond.results[0].steps[0].link_count == 2
    assert uncond.results[0].steps[0].excluded_link_count == 1


def test_find_paths_ranking_order_and_tie_groups() -> None:
    # 5 two-step routes a -> x -> z with different best-link scores:
    # x1: 1:1 uncond (0,0,0)
    # x2: many:1 uncond (0,0,0) -> ties with x1!
    # x3: many:1 conditional (0,0,1)
    # x4: many:many uncond (0,1,0)
    # x5: unknown uncond (1,0,0)
    service = _link_service(
        ["a", "x1", "x2", "x3", "x4", "x5", "z"],
        [
            _pair("a", "x1", _lnk("r", mult="1:1")),
            _pair("x1", "z", _lnk("r", mult="1:1")),
            _pair("a", "x2", _lnk("r", mult="many:1")),
            _pair("x2", "z", _lnk("r", mult="many:1")),
            _pair("a", "x3", _lnk("r", mult="many:1", condition="c")),
            _pair("x3", "z", _lnk("r", mult="many:1")),
            _pair("a", "x4", _lnk("r", mult="many:many")),
            _pair("x4", "z", _lnk("r", mult="1:1")),
            _pair("a", "x5", _lnk("r", mult="unknown")),
            _pair("x5", "z", _lnk("r", mult="1:1")),
        ],
    )
    res = service.find_paths(FindPathsRequest(source_identity_id="a", target_identity_id="z"))
    assert [r.entities[1] for r in res.results] == ["x1", "x2", "x3", "x4", "x5"]
    assert [r.tie_group for r in res.results] == [0, 0, 1, 2, 3]
    assert res.tie_group_count == 4


def test_find_paths_converging_forward_backward_pass_and_phases() -> None:
    # a -> b has both many:1 and 1:many; b -> c has 1:1; c -> d has 1:many
    # Under converging:
    # - step 0 (a->b): both many:1 (to_one) and 1:many (from_one) fit!
    # - step 1 (b->c): 1:1 fits both to_one (if step0=to_one) and from_one -> phase="either"!
    # - step 2 (c->d): 1:many fits only from_one!
    # Also add a route a -> e (1:many) -> f (many:1) -> d which CANNOT converge!
    service = _link_service(
        ["a", "b", "c", "d", "e", "f"],
        [
            _pair("a", "b", _lnk("m21", mult="many:1"), _lnk("12m", mult="1:many")),
            _pair("b", "c", _lnk("eq", mult="1:1")),
            _pair("c", "d", _lnk("fan", mult="1:many")),
            _pair("a", "e", _lnk("fan_early", mult="1:many")),
            _pair("e", "f", _lnk("shrink_late", mult="many:1")),
            _pair("f", "d", _lnk("eq2", mult="1:1")),
        ],
    )
    conv = service.find_paths(
        FindPathsRequest(source_identity_id="a", target_identity_id="d", max_links=3, order="converging")
    )
    assert [r.entities for r in conv.results] == [["a", "b", "c", "d"]]
    steps = conv.results[0].steps
    assert [(l.relation, l.phase) for l in steps[0].links] == [("m21", "to_one"), ("12m", "from_one")]
    assert [(l.relation, l.phase) for l in steps[1].links] == [("eq", "either")]
    assert [(l.relation, l.phase) for l in steps[2].links] == [("fan", "from_one")]
    assert conv.filter_report.unfiltered_total == 2
    assert conv.filter_report.converging_total == 1
    assert any(r.change == {"order": "any"} and r.total == 2 for r in conv.relaxations)


def test_find_paths_via_entities_in_any_order_and_cross_method_relaxations() -> None:
    # Chain a -> v2 -> v1 -> z, plus independent paths a -> v1 -> z and a -> v2 -> z
    service = _link_service(
        ["a", "v1", "v2", "z"],
        [
            _pair("a", "v2", _lnk("r")),
            _pair("v2", "v1", _lnk("r")),
            _pair("v1", "z", _lnk("r")),
            _pair("a", "v1", _lnk("r")),
            _pair("v2", "z", _lnk("r")),
        ],
    )
    # Rejects max_links < len(via) + 1
    with pytest.raises(ValidationError, match="max_links"):
        FindPathsRequest(
            source_identity_id="a", target_identity_id="z", via_identity_ids=["v1", "v2"], max_links=2
        )

    res = service.find_paths(
        FindPathsRequest(
            source_identity_id="a",
            target_identity_id="z",
            via_identity_ids=["v1", "v2"],
            max_links=3,
        )
    )
    # Finds both a -> v1 -> v2 -> z AND a -> v2 -> v1 -> z!
    assert {tuple(r.entities) for r in res.results} == {
        ("a", "v1", "v2", "z"),
        ("a", "v2", "v1", "z"),
    }
    # Cross-method relaxations to find_independent_routes and find_connecting_subgraphs
    cross_methods = {r.method for r in res.relaxations if r.method is not None}
    assert cross_methods == {"graph.find_independent_routes", "graph.find_connecting_subgraphs"}


def test_find_paths_self_links_and_page_link_threshold_collapse(tmp_path) -> None:
    service = same_dataset_service(tmp_path, site=True)
    without_self = service.find_paths(FindPathsRequest(source_identity_id="device", target_identity_id="site"))
    assert [r.entities for r in without_self.results] == [["device", "site"]]
    assert any(r.change == {"self_links": True} for r in without_self.relaxations)

    with_self = service.find_paths(
        FindPathsRequest(source_identity_id="device", target_identity_id="site", self_links=True)
    )
    assert [r.entities for r in with_self.results] == [["device", "site"], ["device", "device", "site"]]
    # Self step lists both forward and reverse readings while counting L1 once
    self_step = with_self.results[1].steps[0]
    assert self_step.link_count == 1
    assert self_step.excluded_link_count == 0
    assert [l.reading for l in self_step.links] == ["forward", "reverse"]

    # Page link threshold collapse: 2 distinct links on page with threshold=1 collapses step links!
    tight = GraphReadService(service.index.snapshot, path_link_threshold=1)
    collapsed = tight.find_paths(
        FindPathsRequest(source_identity_id="device", target_identity_id="site", self_links=True)
    ).model_dump(mode="json")
    assert collapsed["links_omitted"] is True
    assert collapsed["distinct_link_count"] == 2
    assert collapsed["link_threshold"] == 1
    assert all("links" not in step for r in collapsed["results"] for step in r["steps"])
    assert collapsed["results"][1]["steps"][0]["link_count"] == 1


def test_find_paths_cancellation_raises_error(stated_service) -> None:
    cancelled = Event()
    cancelled.set()
    with pytest.raises(RequestCancelledError):
        stated_service.find_paths(
            FindPathsRequest(
                source_identity_id="campaign_identity",
                target_identity_id="conversion_identity",
                max_links=4,
            ),
            cancelled,
        )


# ---- 2. find_independent_routes ------------------------------------------------------------------


def test_find_independent_routes_combines_merges_and_relaxes() -> None:
    # S -> P1 -> T and S -> P2 -> T, plus shared stem S -> M -> P1 -> T and S -> M -> P2 -> T
    # Notice: (S->P1->T, S->P2->T) has 4 distinct pairs.
    # Also create two alternate leg sets using the SAME unordered pairs via a cycle/shared link:
    # S - P1 - X - T and S - X - P2 - T vs S - P1 - T... let's test clean distinct_pair_count & merging!
    service = _link_service(
        ["s", "p1", "p2", "m", "t"],
        [
            _pair("s", "p1", _lnk("r")),
            _pair("p1", "t", _lnk("r")),
            _pair("s", "p2", _lnk("r")),
            _pair("p2", "t", _lnk("r")),
            _pair("s", "m", _lnk("r")),
            _pair("m", "p1", _lnk("r")),
            _pair("m", "p2", _lnk("r")),
        ],
    )
    res = service.find_independent_routes(
        FindIndependentRoutesRequest(
            source_identity_id="s",
            target_identity_id="t",
            participant_identity_ids=["p2", "p1"],
            max_links=3,
        )
    )
    assert res.total >= 1
    best = res.results[0]
    assert best.distinct_pair_count == 4
    assert [leg.participant_identity_id for leg in best.legs] == ["p1", "p2"]
    assert [leg.entities for leg in best.legs] == [["s", "p1", "t"], ["s", "p2", "t"]]
    assert res.filter_report.leg_counts == {"p1": 2, "p2": 2}
    # Cross-method relaxations with 2 participants include find_paths (1 kept participant each) & subgraphs
    cross_methods = {r.method for r in res.relaxations if r.method is not None}
    assert cross_methods == {"graph.find_paths", "graph.find_connecting_subgraphs"}


def test_find_independent_routes_merges_identical_pair_link_sets() -> None:
    # Build two leg combinations that traverse the exact same 6 unordered pairs in different leg assignments:
    # s-a, a-p1, p1-t, s-p2, p2-a, a-t
    # Combo 1: leg p1 = s-a-p1-t, leg p2 = s-p2-a-t -> pairs {s-a, a-p1, p1-t, s-p2, p2-a, a-t}
    # Combo 2: leg p1 = s-p1-a-t? (s-p1 doesn't exist; let's add s-b, b-p1, p1-a, a-t & s-a, a-p2, p2-b, b-t)
    # Better: s-x, x-t, x-p1, p1-t, s-p1, x-p2, p2-t, s-p2:
    # Leg p1 = [s, p1, x, t] (pairs {s-p1, p1-x, x-t}) and Leg p2 = [s, x, p2, t] (pairs {s-x, x-p2, p2-t})
    # Leg p1 = [s, x, p1, t] (pairs {s-x, x-p1, p1-t}) and Leg p2 = [s, p2, x, t] (pairs {s-p2, p2-x, x-t})
    # Those differ on {s-p1, p1-t} vs {p1-t, s-p2}.
    # Exact same pair set:
    # Let legs share edge {x, y} in opposite directions!
    # Edges: s-x, x-y, y-p1, p1-t, s-y, y-x, x-p2, p2-t (Wait: only 1 combination uses all 7 edges!).
    # Exact same pair set with 2 combos:
    # Edges: s-p1, p1-x, x-t, s-x, x-p2, p2-t, s-p2, p1-t -> wait:
    # Combo A: p1=[s, x, p1, t] ({s-x, x-p1, p1-t}), p2=[s, p2, x, t] ({s-p2, p2-x, x-t}) -> union = {s-x, x-p1, p1-t, s-p2, p2-x, x-t}
    # Combo B: if we have symmetric edges, Combo B: p1=[s, p1, x, t] ({s-p1, p1-x, x-t}) needs s-p1.
    # For same union of pairs without adding extra edges:
    # Take undirected edges: {s-a, a-p1, p1-b, b-t, s-b, b-p2, p2-a, a-t}!
    # Combo 1: p1=[s, a, p1, b, t] (4 steps), p2=[s, b, p2, a, t] (4 steps) -> ALL 8 edges!
    # Wait, still 1 combo. What about:
    # Edges: {s-x, x-t, s-y, y-t, x-p1, y-p1, x-p2, y-p2} (8 edges)
    # Combo 1: p1=[s, x, p1, y, t], p2=[s, y, p2, x, t] -> uses {s-x, x-p1, p1-y, y-t, s-y, y-p2, p2-x, x-t} = ALL 8 edges!
    # Combo 2: p1=[s, y, p1, x, t], p2=[s, x, p2, y, t] -> uses {s-y, y-p1, p1-x, x-t, s-x, x-p2, p2-y, y-t} = EXACT SAME 8 edges!
    service = _link_service(
        ["s", "t", "x", "y", "p1", "p2"],
        [
            _pair("s", "x", _lnk("r", mult="1:1")),
            _pair("x", "t", _lnk("r", mult="1:1")),
            _pair("s", "y", _lnk("r", mult="1:1")),
            _pair("y", "t", _lnk("r", mult="1:1")),
            _pair("x", "p1", _lnk("r", mult="1:1")),
            _pair("y", "p1", _lnk("r", mult="1:1")),
            _pair("x", "p2", _lnk("r", mult="1:1")),
            _pair("y", "p2", _lnk("r", mult="1:1")),
        ],
    )
    res = service.find_independent_routes(
        FindIndependentRoutesRequest(
            source_identity_id="s",
            target_identity_id="t",
            participant_identity_ids=["p1", "p2"],
            max_links=4,
        )
    )
    merged_eight = [r for r in res.results if r.distinct_pair_count == 8]
    assert len(merged_eight) == 1
    assert merged_eight[0].alternative_leg_sets == 1


# ---- 3. find_connecting_subgraphs ----------------------------------------------------------------


def test_find_connecting_subgraphs_star_schema_and_k2_bridges() -> None:
    # Star schema: S -- Fact, T -- Fact, P1 -- Fact (k_unnamed=1 connects all 3 via Fact!)
    star = _link_service(
        ["s", "t", "p1", "fact"],
        [
            _pair("s", "fact", _lnk("r", mult="1:many")),
            _pair("t", "fact", _lnk("r", mult="1:many")),
            _pair("p1", "fact", _lnk("r", mult="1:many")),
        ],
    )
    k0 = star.find_connecting_subgraphs(
        FindConnectingSubgraphsRequest(
            source_identity_id="s", target_identity_id="t", participant_identity_ids=["p1"], k_unnamed=0
        )
    )
    assert k0.total == 0
    assert any(r.change == {"k_unnamed": 1} and r.total == 1 for r in k0.relaxations)

    k1 = star.find_connecting_subgraphs(
        FindConnectingSubgraphsRequest(
            source_identity_id="s", target_identity_id="t", participant_identity_ids=["p1"], k_unnamed=1
        )
    )
    assert k1.total == 1
    assert k1.results[0].entities == ["fact", "p1", "s", "t"]
    assert k1.results[0].unnamed_identity_ids == ["fact"]
    assert len(k1.results[0].pairs) == 3
    # All subgraph pairs are in ascending forward reading
    for pair in k1.results[0].pairs:
        assert pair.endpoints[0] < pair.endpoints[1]
        assert all(l.reading == "forward" for l in pair.links)

    # k=2 independent bridges (u and v are NOT linked to each other): s -- u -- p1 -- v -- t
    two_indep = _link_service(
        ["s", "t", "p1", "u", "v"],
        [
            _pair("s", "u", _lnk("r", mult="1:1")),
            _pair("u", "p1", _lnk("r", mult="1:1")),
            _pair("p1", "v", _lnk("r", mult="1:1")),
            _pair("v", "t", _lnk("r", mult="1:1")),
        ],
    )
    r2_indep = two_indep.find_connecting_subgraphs(
        FindConnectingSubgraphsRequest(
            source_identity_id="s", target_identity_id="t", participant_identity_ids=["p1"], k_unnamed=2
        )
    )
    assert r2_indep.total == 1
    assert r2_indep.results[0].unnamed_identity_ids == ["u", "v"]

    # k=2 linked pair bridge: s -- u -- v -- t and p1 -- u
    two_linked = _link_service(
        ["s", "t", "p1", "u", "v"],
        [
            _pair("s", "u", _lnk("r", mult="1:1")),
            _pair("p1", "u", _lnk("r", mult="1:1")),
            _pair("u", "v", _lnk("r", mult="1:1")),
            _pair("v", "t", _lnk("r", mult="1:1")),
        ],
    )
    r2_linked = two_linked.find_connecting_subgraphs(
        FindConnectingSubgraphsRequest(
            source_identity_id="s", target_identity_id="t", participant_identity_ids=["p1"], k_unnamed=2
        )
    )
    assert r2_linked.total == 1
    assert r2_linked.results[0].unnamed_identity_ids == ["u", "v"]


def test_find_connecting_subgraphs_symmetric_multiplicity_and_cap() -> None:
    with pytest.raises(ValidationError, match="symmetric"):
        FindConnectingSubgraphsRequest(
            source_identity_id="s",
            target_identity_id="t",
            participant_identity_ids=["p1"],
            multiplicity=["many:1"],
        )

    # Symmetric set [1:many, many:1] is accepted
    req = FindConnectingSubgraphsRequest(
        source_identity_id="s",
        target_identity_id="t",
        participant_identity_ids=["p1"],
        multiplicity=["1:many", "many:1"],
    )
    assert set(req.multiplicity) == {Multiplicity.ONE_TO_MANY, Multiplicity.MANY_TO_ONE}

    # Cap sets lower_bound=True
    clique = _link_service(
        ["s", "t", "p1", "u1", "u2"],
        [
            _pair("s", "p1", _lnk("r", mult="1:1")),
            _pair("p1", "t", _lnk("r", mult="1:1")),
            _pair("s", "u1", _lnk("r", mult="1:1")),
            _pair("t", "u1", _lnk("r", mult="1:1")),
            _pair("s", "u2", _lnk("r", mult="1:1")),
            _pair("t", "u2", _lnk("r", mult="1:1")),
        ],
    )
    idx = clique.index.entity_link_index
    q = ConnectingSubgraphsQuery(
        source=idx.entity_id_of("s"),
        target=idx.entity_id_of("t"),
        participants=(idx.entity_id_of("p1"),),
        k_unnamed=1,
    )
    full = search_connecting_subgraphs(idx, q)
    assert len(full.results) == 3 and full.lower_bound is False
    exact_cap = search_connecting_subgraphs(idx, q, cap=3)
    assert len(exact_cap.results) == 3 and exact_cap.lower_bound is False
    two_cap = search_connecting_subgraphs(idx, q, cap=2)
    assert len(two_cap.results) == 2 and two_cap.lower_bound is True
    capped = search_connecting_subgraphs(idx, q, cap=1)
    assert len(capped.results) == 1 and capped.lower_bound is True

    # filter_report reports only unfiltered & unconditional totals
    resp = clique.find_connecting_subgraphs(
        FindConnectingSubgraphsRequest(
            source_identity_id="s", target_identity_id="t", participant_identity_ids=["p1"], k_unnamed=1
        )
    )
    assert set(resp.filter_report.model_dump()) == {
        "unfiltered_total",
        "unfiltered_is_lower_bound",
        "unconditional_total",
        "unconditional_is_lower_bound",
    }
    assert resp.filter_report.unfiltered_total == 3
    assert resp.filter_report.unconditional_total == 3


def test_independent_routes_small_cap_does_not_drop_better_tied_distinct_pairs() -> None:
    """H2: a later combination with equal distinct_pairs (6) and higher max_leg_steps (4 vs 3)
    but fewer conditional pairs (0 vs 2) must beat the cutoff rather than being stopped early."""
    s = _link_service(
        ["s", "t", "p1", "p2", "x1", "y1", "m", "n"],
        [
            # Combo (A, A): 3+3 = 6 distinct pairs, 2 conditional, max_leg_steps = 3 (pulled first).
            # Uses 1:many from s -> p1/p2 -> x1/y1 -> t (all from_one phase under converging).
            _pair("s", "p1", _lnk("c_p1", mult="1:many", reverse=True, condition="cond_p1")),
            _pair("p1", "x1", _lnk("p1_x1", mult="1:many")),
            _pair("x1", "t", _lnk("x1_t", mult="1:many", reverse=True)),
            _pair("s", "p2", _lnk("c_p2", mult="1:many", reverse=True, condition="cond_p2")),
            _pair("p2", "y1", _lnk("p2_y1", mult="1:many")),
            _pair("y1", "t", _lnk("y1_t", mult="1:many", reverse=True)),
            # Combo (B, B): 4+4 sharing (s,m) and (n,t) = 6 distinct pairs, 0 conditional, max_leg_steps = 4.
            # All many:1 (to_one phase under converging), so s->p1 (1:many) cannot shortcut via p1->n (many:1)!
            _pair("s", "m", _lnk("s_m", mult="many:1", reverse=True)),
            _pair("m", "p1", _lnk("m_p1", mult="many:1")),
            _pair("p1", "n", _lnk("p1_n", mult="many:1", reverse=True)),
            _pair("m", "p2", _lnk("m_p2", mult="many:1")),
            _pair("p2", "n", _lnk("p2_n", mult="many:1", reverse=True)),
            _pair("n", "t", _lnk("n_t", mult="many:1")),
        ],
    )
    idx = s.index.entity_link_index
    q = IndependentRoutesQuery(
        source=idx.entity_id_of("s"),
        target=idx.entity_id_of("t"),
        participants=(idx.entity_id_of("p1"), idx.entity_id_of("p2")),
        max_links=4,
        flt=LinkFilter(converging=True),
    )
    capped = search_independent_routes(idx, q, cap=1)
    assert capped.lower_bound is True
    assert len(capped.results) == 1
    best = capped.results[0]
    assert best.distinct_pair_count == 6
    assert best.key == (6, 0, 0, 0, 4)
    assert [tuple(idx.identity_of(e).identity_id for e in leg.entities) for leg in best.legs] == [
        ("s", "m", "p1", "n", "t"),
        ("s", "m", "p2", "n", "t"),
    ]


def test_independent_routes_leg_counts_unfiltered_when_another_participant_has_zero_legs() -> None:
    """H4: leg_counts reports full unfiltered leg counts per participant even if one has 0 legs."""
    s = _link_service(
        ["s", "t", "p1", "p2", "a", "b"],
        [
            # 3 distinct legs for p1: (s,p1,t), (s,a,p1,t), (s,b,p1,t); 0 legs for p2
            _pair("s", "p1", _lnk("sp1", mult="1:1")),
            _pair("p1", "t", _lnk("p1t", mult="1:1")),
            _pair("s", "a", _lnk("sa", mult="1:1")),
            _pair("a", "p1", _lnk("ap1", mult="1:1")),
            _pair("s", "b", _lnk("sb", mult="1:1")),
            _pair("b", "p1", _lnk("bp1", mult="1:1")),
        ],
    )
    resp = s.find_independent_routes(
        FindIndependentRoutesRequest(
            source_identity_id="s",
            target_identity_id="t",
            participant_identity_ids=["p1", "p2"],
            max_links=3,
        )
    )
    assert resp.total == 0
    assert resp.filter_report.unfiltered_total == 0
    assert resp.filter_report.leg_counts == {"p1": 3, "p2": 0}


def test_cross_method_subgraph_relaxation_records_dropped_directional_filters() -> None:
    """H3: cross-method subgraph relaxations record dropped match_existence and order."""
    # Star around named participant p1 connecting s, t, and p2 (k_unnamed=0 subgraph exists,
    # while no path/independent route visits leaf p2 without revisiting p1, and optional links
    # fail match_existence=["always"]).
    s = _link_service(
        ["s", "t", "p1", "p2"],
        [
            _pair("p1", "s", _lnk("p1s", mult="1:1", me=("optional", "optional"))),
            _pair("p1", "t", _lnk("p1t", mult="1:1", me=("optional", "optional"))),
            _pair("p1", "p2", _lnk("p1p2", mult="1:1", me=("optional", "optional"))),
        ],
    )
    resp_paths = s.find_paths(
        FindPathsRequest(
            source_identity_id="s",
            target_identity_id="t",
            via_identity_ids=["p1", "p2"],
            max_links=3,
            match_existence=["always"],
            order="converging",
        )
    )
    sg_relaxes = [r for r in resp_paths.relaxations if r.method == "graph.find_connecting_subgraphs"]
    assert sg_relaxes
    assert sg_relaxes[0].change["match_existence"] is None
    assert sg_relaxes[0].change["order"] == "any"
    assert sg_relaxes[0].change["k_unnamed"] == 0

    # Also test entity_names includes via entities even when results are empty (L3)
    assert resp_paths.results == []
    assert "p1" in resp_paths.entity_names and "p2" in resp_paths.entity_names

    resp_indep = s.find_independent_routes(
        FindIndependentRoutesRequest(
            source_identity_id="s",
            target_identity_id="t",
            participant_identity_ids=["p1", "p2"],
            max_links=2,
            match_existence=["always"],
            order="converging",
        )
    )
    sg_indep = [r for r in resp_indep.relaxations if r.method == "graph.find_connecting_subgraphs"]
    assert sg_indep
    assert sg_indep[0].change["match_existence"] is None
    assert sg_indep[0].change["order"] == "any"


def test_self_links_multiple_entities_and_through_entities_excludes_endpoints() -> None:
    """M6 & M8: multi-entity self-links work per entity; through_entities excludes source/target."""
    s = _link_service(
        ["s", "a", "b", "t"],
        [
            _pair("s", "a", _lnk("sa", mult="1:1")),
            _pair("a", "a", _lnk("aa", mult="1:1", labels=("parent", "child"))),
            _pair("a", "b", _lnk("ab", mult="1:1")),
            _pair("b", "b", _lnk("bb", mult="1:1", labels=("parent", "child"))),
            _pair("b", "t", _lnk("bt", mult="1:1")),
        ],
    )
    resp = s.find_paths(
        FindPathsRequest(
            source_identity_id="s", target_identity_id="t", max_links=5, self_links=True
        )
    )
    entity_seqs = [r.entities for r in resp.results]
    assert ["s", "a", "a", "b", "b", "t"] in entity_seqs

    # M8: on device -> device -> site, source 'device' must NOT appear in through_entities
    dev = _link_service(
        ["device", "site"],
        [
            _pair("device", "device", _lnk("connected", mult="1:1", labels=("left", "right"))),
            _pair("device", "site", _lnk("installed at", mult="many:1")),
        ],
    )
    dev_resp = dev.find_paths(
        FindPathsRequest(
            source_identity_id="device", target_identity_id="site", max_links=2, self_links=True
        )
    )
    assert any(r.entities == ["device", "device", "site"] for r in dev_resp.results)
    through_ids = [t.identity_id for t in dev_resp.filter_report.through_entities]
    assert "device" not in through_ids and "site" not in through_ids


def test_work_cap_mid_search_cancellation_and_relaxation_bounds() -> None:
    """Work-cap exhaustion, mid-search cancellation, and lower_bound relaxation keep behavior."""
    s = _link_service(
        ["s", "t", "p1", "p2", "a", "b", "c"],
        [
            _pair("s", "a", _lnk("sa", mult="many:many", condition="c1")),
            _pair("a", "p1", _lnk("ap1", mult="1:1")),
            _pair("p1", "t", _lnk("p1t", mult="1:1")),
            _pair("s", "b", _lnk("sb", mult="1:1")),
            _pair("b", "p2", _lnk("bp2", mult="1:1")),
            _pair("p2", "t", _lnk("p2t", mult="1:1")),
            _pair("s", "c", _lnk("sc", mult="1:1")),
            _pair("c", "t", _lnk("ct", mult="1:1")),
            _pair("a", "b", _lnk("ab", mult="1:1")),
            _pair("b", "c", _lnk("bc", mult="1:1")),
            _pair("p1", "p2", _lnk("p1p2", mult="1:1")),
        ],
    )
    idx = s.index.entity_link_index
    e = idx.entity_id_of

    # 1. work_cap exhaustion sets lower_bound=True on all 3 search engines
    pq = PathsQuery(source=e("s"), target=e("t"), max_links=4)
    assert search_paths(idx, pq, work_cap=1).lower_bound is True

    iq = IndependentRoutesQuery(source=e("s"), target=e("t"), participants=(e("p1"), e("p2")), max_links=4)
    assert search_independent_routes(idx, iq, work_cap=1).lower_bound is True

    cq = ConnectingSubgraphsQuery(source=e("s"), target=e("t"), participants=(e("p1"),), k_unnamed=2)
    assert search_connecting_subgraphs(idx, cq, work_cap=1).lower_bound is True

    # 2. Mid-search cancellation after N polls raises RequestCancelledError on all 3 engines
    def cancel_after(n: int):
        calls = {"n": 0}

        def _cancelled() -> bool:
            calls["n"] += 1
            return calls["n"] >= n

        return _cancelled

    with pytest.raises(RequestCancelledError):
        search_paths(idx, pq, cancelled=cancel_after(3))
    with pytest.raises(RequestCancelledError):
        search_independent_routes(idx, iq, cancelled=cancel_after(3))
    with pytest.raises(RequestCancelledError):
        search_connecting_subgraphs(idx, cq, cancelled=cancel_after(3))

    # 3. Within-method relaxations & shared sweep_work_cap (M1 & Cycle 2 shared budget)
    filtered_pq = PathsQuery(
        source=e("s"),
        target=e("t"),
        max_links=3,
        flt=LinkFilter(multiplicity=frozenset({Multiplicity.ONE_TO_ONE})),
    )
    relaxes_lb = paths_relaxations(idx, filtered_pq, main_total=1)
    assert any("multiplicity" in r.change for r in relaxes_lb)

    # Tight sweep_work_cap bounds total relaxation work across widenings without crashing
    relaxes_tight = paths_relaxations(idx, filtered_pq, main_total=0, sweep_work_cap=2)
    assert isinstance(relaxes_tight, list)
    # Independent routes search and relaxations strictly bound work_used <= work_cap
    bounded_ir = search_independent_routes(idx, iq, work_cap=10)
    assert bounded_ir.work_used <= 10
    relaxes_ir = independent_routes_relaxations(idx, iq, main_total=0, sweep_work_cap=2)
    assert isinstance(relaxes_ir, list)


def test_avoid_identity_ids_dedup_before_50_limit() -> None:
    """L2: avoid_identity_ids enforces <= 50 distinct entries after deduplication."""
    dup_51 = ["avoid_0"] * 51
    assert FindPathsRequest(
        source_identity_id="s", target_identity_id="t", avoid_identity_ids=dup_51
    ).avoid_identity_ids == ["avoid_0"]
    assert FindIndependentRoutesRequest(
        source_identity_id="s",
        target_identity_id="t",
        participant_identity_ids=["p1", "p2"],
        avoid_identity_ids=dup_51,
    ).avoid_identity_ids == ["avoid_0"]
    assert FindConnectingSubgraphsRequest(
        source_identity_id="s",
        target_identity_id="t",
        participant_identity_ids=["p1"],
        avoid_identity_ids=dup_51,
    ).avoid_identity_ids == ["avoid_0"]

    distinct_51 = [f"avoid_{i}" for i in range(51)]
    for cls, extra in (
        (FindPathsRequest, {}),
        (FindIndependentRoutesRequest, {"participant_identity_ids": ["p1", "p2"]}),
        (FindConnectingSubgraphsRequest, {"participant_identity_ids": ["p1"]}),
    ):
        with pytest.raises(ValidationError, match="at most 50 distinct"):
            cls(source_identity_id="s", target_identity_id="t", avoid_identity_ids=distinct_51, **extra)
