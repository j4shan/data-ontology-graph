"""Bounded-structure lexical search over graph objects (product object-search; system design 2.2)."""

import pytest
from pydantic import ValidationError

from data_ontology_graph.service.contracts import SearchRequest
from data_ontology_graph.service.read import GraphReadService
from data_ontology_graph.service.search import normalize_term

PG_EU = "pg-eu:crm.public.customer"


def _group(response, kind):
    return next(group for group in response.groups if group.kind == kind)


def _subjects(group):
    return [dict(zip(group.subject_row_header, row)) for row in group.subject_rows]


def _matches(response):
    return [
        {"kind": group.kind, **dict(zip(group.match_row_header, row))}
        for group in response.groups
        for row in group.match_rows
    ]


def test_normalize_term_is_mechanical_and_deterministic() -> None:
    assert normalize_term("  Client_ID  ") == "client id"
    assert normalize_term("AccountHolder") == "account holder"
    assert normalize_term("CLIENT-ID") == "client id"


def test_search_matches_identity_synonyms_and_prefixes(lending_service) -> None:
    service = lending_service

    client = service.search(SearchRequest(query="CLIENT"))
    assert client.normalized_query == "client"
    ident_matches = [m for m in _matches(client) if m["kind"] == "identity"]
    assert any(
        m["key"] == "customer_identity" and m["match_type"] == "exact" and m["match_field"] == "synonym"
        for m in ident_matches
    )

    prefix = service.search(SearchRequest(query="cli"))
    assert any(m["key"] == "customer_identity" for m in _matches(prefix))
    assert all(m["match_type"] == "prefix" for m in _matches(prefix))


def test_search_reports_every_matching_structured_value_once(lending_service) -> None:
    response = lending_service.search(SearchRequest(query="account", kind=["dataset"]))
    rows = [
        (match["match_type"], match["match_field"], match["matched_value"])
        for match in _matches(response)
        if match["key"] == "sqlite:lending.account"
    ]

    assert ("exact", "node_id", "sqlite:lending.account") in rows
    assert ("exact", "qualified_name", "lending.main.account") in rows
    assert len(rows) == len(set(rows))
    # Descriptions and removed display_name/synonyms/tags are not indexed.
    assert all(
        field in {"node_id", "qualified_name", "accessor"}
        for _, field, _ in rows
    )


def test_search_rows_follow_phase2_headers_and_four_kinds(lending_service) -> None:
    response = lending_service.search(SearchRequest(query="account", limit=1000))

    assert [group.kind for group in response.groups] == [
        "column",
        "dataset",
        "entity_definition",
        "identity",
    ]
    assert [group.subject_row_header for group in response.groups] == [
        ["key", "node_id", "column_name"],
        ["key", "qualified_name", "unknown_fields"],
        [
            "key",
            "expression",
            "node_id",
            "identity_id",
            "dataset_columns",
            "unknown_fields",
        ],
        ["key", "name"],
    ]
    for group in response.groups:
        assert group.match_row_header == [
            "key",
            "match_type",
            "match_field",
            "matched_term",
            "matched_value",
        ]
        keys = [row[0] for row in group.subject_rows]
        assert len(keys) == len(set(keys))
        assert {row[0] for row in group.match_rows} == set(keys)
        assert all(len(row) == len(group.subject_row_header) for row in group.subject_rows)
        assert all(len(row) == len(group.match_row_header) for row in group.match_rows)
    identity = _subjects(_group(response, "identity"))
    assert {"key": "account_identity", "name": "Account identity"} in identity


def test_search_limits_each_kind_separately(lending_service) -> None:
    response = lending_service.search(SearchRequest(query="account", limit=2))

    assert all(len(group.subject_rows) <= 2 for group in response.groups)
    assert _group(response, "column").truncated is True
    assert _group(response, "dataset").subject_rows
    assert _group(response, "identity").subject_rows
    assert response.truncated is True


def test_search_returns_only_requested_kinds_and_rejects_entity_relationship(lending_service) -> None:
    response = lending_service.search(
        SearchRequest(query="account", kind=["identity", "dataset"], limit=1000)
    )

    assert [group.kind for group in response.groups] == ["dataset", "identity"]
    assert all(group.subject_rows for group in response.groups)

    with pytest.raises(ValidationError, match="at least 1 item"):
        SearchRequest(query="account", kind=[])
    with pytest.raises(ValidationError, match="get_entity_links"):
        SearchRequest.model_validate({"query": "account", "kind": ["entity_relationship"]})
    with pytest.raises(ValidationError, match="Input should be"):
        SearchRequest.model_validate({"query": "account", "kind": ["relationship"]})


def test_search_orders_subjects_by_best_match_then_structured_label(lending_service) -> None:
    response = lending_service.search(SearchRequest(query="acc", limit=1000))
    exact = lending_service.search(SearchRequest(query="account", limit=1000))

    for result in (response, exact):
        ranks = {"exact": 0, "prefix": 1, "phrase": 2, "all_words": 3}
        for group in result.groups:
            best: dict[str, int] = {}
            for row in group.match_rows:
                best[row[0]] = min(best.get(row[0], 4), ranks[row[1]])
            if group.kind == "column":
                labels = {row[0]: row[2] for row in group.subject_rows}
            elif group.kind == "entity_definition":
                labels = {row[0]: row[3] for row in group.subject_rows}
            else:
                labels = {row[0]: row[1] for row in group.subject_rows}
            sort_keys = [
                (
                    best[key],
                    normalize_term(labels[key]),
                    int(key[1:]) if group.kind in ("column", "entity_definition") else key,
                )
                for key in (row[0] for row in group.subject_rows)
            ]
            assert sort_keys == sorted(sort_keys)


def test_search_matches_name_and_qualified_name_fragments_word_by_word(lending_snapshot) -> None:
    snapshot = lending_snapshot
    snapshot.logical_identities[0].name = "Master Production Schedule"
    snapshot.nodes[0].qualified_name = "lending.main.master_production_schedule"
    service = GraphReadService(snapshot)

    response = service.search(SearchRequest(query="production sched", limit=1000))
    assert [
        (match["kind"], match["key"], match["match_type"], match["match_field"])
        for match in _matches(response)
    ] == [
        ("dataset", "sqlite:lending.account", "phrase", "qualified_name"),
        ("identity", "account_identity", "phrase", "name"),
    ]
    assert _matches(response)[1]["matched_term"] == "production schedule"
    assert _matches(response)[1]["matched_value"] == "Master Production Schedule"


def test_search_matches_qualified_name_fragments(lending_service) -> None:
    phrase = lending_service.search(SearchRequest(query="main.account_hol", kind=["dataset"]))
    assert [
        (match["key"], match["match_type"], match["match_field"], match["matched_term"])
        for match in _matches(phrase)
    ] == [
        (
            "sqlite:lending.account_holder",
            "phrase",
            "qualified_name",
            "main account holder",
        )
    ]

    scattered = lending_service.search(SearchRequest(query="holder lending", kind=["dataset"]))
    assert [
        (match["key"], match["match_type"], match["match_field"], match["matched_term"])
        for match in _matches(scattered)
    ] == [
        ("sqlite:lending.account_holder", "all_words", "qualified_name", "holder lending")
    ]


def test_search_does_not_index_free_text_descriptions_expressions_or_links(
    lending_service,
    stated_service,
    example_service,
) -> None:
    # Column/dataset descriptions are free text and not indexed.
    assert _matches(lending_service.search(SearchRequest(query="opening branch"))) == []
    # Entity link relation/condition/labels text is not indexed.
    assert _matches(stated_service.search(SearchRequest(query="shipped"))) == []
    assert _matches(stated_service.search(SearchRequest(query="reporting employee"))) == []
    # Unknown claims are never indexed as terms, while unknown_fields is still reported.
    assert _matches(example_service.search(SearchRequest(query="unknown"))) == []
    dataset = next(
        subject
        for subject in _subjects(
            _group(example_service.search(SearchRequest(query="dataset_b")), "dataset")
        )
        if subject["key"] == "dataset_b"
    )
    assert dataset["unknown_fields"] == ["grain"]


def test_search_ranks_an_identity_by_its_best_match(lending_snapshot) -> None:
    snapshot = lending_snapshot
    snapshot.logical_identities[0].name = "Master Production Schedule"
    snapshot.logical_identities[0].synonyms = ["production schedule"]
    response = GraphReadService(snapshot).search(
        SearchRequest(query="production schedule", kind=["identity"], limit=1000)
    )

    assert [
        (match["match_type"], match["match_field"]) for match in _matches(response)
    ] == [("exact", "synonym"), ("phrase", "name")]


def test_search_reports_unknown_claims_on_catalog_definitions(lending_service) -> None:
    response = lending_service.search(
        SearchRequest(query="region_id", kind=["entity_definition"], limit=1000)
    )
    definition = next(
        subject
        for subject in _subjects(_group(response, "entity_definition"))
        if subject["node_id"] == "sqlite:lending.account"
        and subject["identity_id"] == "region_identity"
    )
    assert definition["unknown_fields"] == ["conforms"]


@pytest.mark.parametrize(
    ("query", "node_id", "value"),
    [
        ("crm-eu", PG_EU, "crm-eu"),
        ("snowflake", "sf-amer:SALES.CORE.ORDERS", "snowflake"),
        (
            "chinacloudapi",
            "adls-cn:supply.shipments",
            "abfss://supply@acmecnsupply.dfs.core.chinacloudapi.cn/shipments/",
        ),
        ("login", "mongo-apac:app.customer_logins", "login"),
    ],
)
def test_search_matches_accessor_kind_endpoint_labels_and_nested_properties(
    open_accessor_service,
    query: str,
    node_id: str,
    value: str,
) -> None:
    response = open_accessor_service.search(SearchRequest(query=query, kind=["dataset"]))
    matches = [
        dict(zip(group.match_row_header, row))
        for group in response.groups
        for row in group.match_rows
    ]
    assert any(
        match["key"] == node_id
        and match["match_field"] == "accessor"
        and match["matched_value"] == value
        for match in matches
    )
