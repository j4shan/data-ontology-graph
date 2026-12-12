import json
from pathlib import Path

import yaml

from data_ontology_graph.builder import (
    IntermediaryValidationError,
    build_snapshot_from_yaml,
    load_intermediary_directory,
    load_intermediary_yaml,
    validate_intermediary_yaml,
)
from data_ontology_graph.builder.intermediary import (
    intermediary_directory_json_schema,
    intermediary_json_schema,
)
from testkit import INVALID_EXAMPLE, LENDING, OPEN_ACCESSOR, SCHEMAS, STATED, VALID_EXAMPLE


SCHEMA = SCHEMAS / "intermediary.schema.json"
DIRECTORY_SCHEMA = SCHEMAS / "intermediary-directory.schema.json"


def _write_yaml(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8")


def _manifest_directory(tmp_path: Path, *, split_nodes: bool = True) -> tuple[Path, dict]:
    payload = yaml.safe_load(VALID_EXAMPLE.read_text(encoding="utf-8"))
    yaml_directory = tmp_path / "yaml"
    yaml_directory.mkdir()
    _write_yaml(
        yaml_directory / "identities.yaml",
        {
            "schema_version": "1",
            "logical_identities": payload["logical_identities"],
        },
    )
    node_paths = ["nodes-b.yaml", "nodes-a.yaml"] if split_nodes else ["nodes.yaml"]
    if split_nodes:
        _write_yaml(
            yaml_directory / node_paths[0],
            {"schema_version": "1", "nodes": [payload["nodes"][1]]},
        )
        _write_yaml(
            yaml_directory / node_paths[1],
            {"schema_version": "1", "nodes": [payload["nodes"][0]]},
        )
    else:
        _write_yaml(
            yaml_directory / node_paths[0],
            {"schema_version": "1", "nodes": payload["nodes"]},
        )
    _write_yaml(
        tmp_path / "directory-manifest.yaml",
        {
            "schema_version": "1",
            "logical_identities": "identities.yaml",
            "nodes": node_paths,
        },
    )
    return yaml_directory, payload


def _rules(path: Path) -> set[str]:
    return {finding.rule for finding in validate_intermediary_yaml(path).findings}


def test_source_controlled_schema_matches_validator_model() -> None:
    assert json.loads(SCHEMA.read_text(encoding="utf-8")) == intermediary_json_schema()
    assert json.loads(DIRECTORY_SCHEMA.read_text(encoding="utf-8")) == (
        intermediary_directory_json_schema()
    )


def test_examples_show_acceptance_and_actionable_rejection() -> None:
    assert validate_intermediary_yaml(VALID_EXAMPLE).valid is True
    # The valid example also shows a cross-entity relationship with a self-pair link.
    assert [
        relationship.endpoints
        for relationship in load_intermediary_yaml(VALID_EXAMPLE).entity_relationships
    ] == [("customer_identity", "customer_identity")]

    report = validate_intermediary_yaml(INVALID_EXAMPLE)
    assert report.valid is False
    assert report.findings[0].location == (
        "$.nodes[0].entity_definitions[0].dataset_columns"
    )
    assert report.findings[0].rule == "value_error"
    assert "must not contain duplicate columns" in report.findings[0].message

    try:
        load_intermediary_yaml(INVALID_EXAMPLE)
    except IntermediaryValidationError as error:
        assert error.findings == report.findings
    else:
        raise AssertionError("invalid intermediary reached ingestion")


def test_yaml_syntax_finding_includes_line_and_column(tmp_path: Path) -> None:
    invalid = tmp_path / "syntax.yaml"
    invalid.write_text("schema_version: '2'\nnodes: [\n", encoding="utf-8")
    report = validate_intermediary_yaml(invalid)
    assert report.valid is False
    assert report.findings[0].rule == "yaml_syntax"
    assert report.findings[0].line is not None
    assert report.findings[0].column is not None


def test_unknown_top_level_keys_are_rejected(tmp_path: Path) -> None:
    payload = yaml.safe_load(VALID_EXAMPLE.read_text(encoding="utf-8"))
    payload["notes"] = []
    invalid = tmp_path / "unknown-key.yaml"
    invalid.write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8")

    report = validate_intermediary_yaml(invalid)
    assert report.valid is False
    assert report.findings[0].location == "$.notes"
    assert report.findings[0].rule == "extra_forbidden"


def test_definition_properties_are_required_and_may_be_unknown(tmp_path: Path) -> None:
    payload = yaml.safe_load(VALID_EXAMPLE.read_text(encoding="utf-8"))
    definition = payload["nodes"][0]["entity_definitions"][0]
    del definition["total"]
    definition["unique"] = "unknown"
    invalid = tmp_path / "missing-total.yaml"
    invalid.write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8")

    report = validate_intermediary_yaml(invalid)
    assert report.valid is False
    assert [finding.location for finding in report.findings] == [
        "$.nodes[0].entity_definitions[0].total"
    ]


def test_grain_column_validation_rules(tmp_path: Path) -> None:
    payload = yaml.safe_load(VALID_EXAMPLE.read_text(encoding="utf-8"))
    # Unordered columns are accepted in grain.
    payload["nodes"][0]["grain"]["columns"] = ["c3", "c1"]
    valid_path = tmp_path / "unordered-grain.yaml"
    _write_yaml(valid_path, payload)
    assert validate_intermediary_yaml(valid_path).valid is True

    # Missing column is rejected before build.
    payload["nodes"][0]["grain"]["columns"] = ["c1", "missing"]
    missing_path = tmp_path / "missing-grain-col.yaml"
    _write_yaml(missing_path, payload)
    report = validate_intermediary_yaml(missing_path)
    assert report.valid is False
    assert "grain uses missing columns" in report.findings[0].message

    # Duplicate grain column is rejected before build.
    payload["nodes"][0]["grain"]["columns"] = ["c1", "c1"]
    dup_path = tmp_path / "dup-grain-col.yaml"
    _write_yaml(dup_path, payload)
    report = validate_intermediary_yaml(dup_path)
    assert report.valid is False
    assert "must not contain duplicate columns" in report.findings[0].message


def test_blank_expression_is_rejected_before_build(tmp_path: Path) -> None:
    payload = yaml.safe_load(VALID_EXAMPLE.read_text(encoding="utf-8"))
    payload["nodes"][0]["entity_definitions"][0]["expression"] = "   "
    path = tmp_path / "blank-expression.yaml"
    _write_yaml(path, payload)
    report = validate_intermediary_yaml(path)
    assert report.valid is False
    assert report.findings[0].location == "$.nodes[0].entity_definitions[0].expression"


def test_manifest_directory_is_assembled_deterministically(tmp_path: Path) -> None:
    yaml_directory, payload = _manifest_directory(tmp_path)

    definition = load_intermediary_directory(yaml_directory)
    snapshot, report = build_snapshot_from_yaml(yaml_directory)

    assert [node.node_id for node in definition.nodes] == sorted(
        node["node_id"] for node in payload["nodes"]
    )
    assert report.node_count == len(payload["nodes"])
    assert report.entity_definition_count == 2
    assert report.entity_relationship_count == 0
    assert report.entity_link_count == 0


def test_directory_requires_valid_sibling_manifest(tmp_path: Path) -> None:
    yaml_directory = tmp_path / "yaml"
    yaml_directory.mkdir()
    assert _rules(yaml_directory) == {"missing_manifest"}

    (tmp_path / "directory-manifest.yaml").write_text("nodes: [\n", encoding="utf-8")
    report = validate_intermediary_yaml(yaml_directory)
    assert report.valid is False
    assert report.findings[0].rule == "yaml_syntax"
    assert report.findings[0].line is not None


def test_manifest_requires_the_schema_version_and_all_collection_owners(tmp_path: Path) -> None:
    yaml_directory = tmp_path / "yaml"
    yaml_directory.mkdir()
    _write_yaml(
        tmp_path / "directory-manifest.yaml",
        {"schema_version": "2", "logical_identities": "identities.yaml", "nodes": []},
    )

    report = validate_intermediary_yaml(yaml_directory)
    assert report.valid is False
    locations = {finding.location for finding in report.findings}
    assert "directory-manifest.yaml:$.schema_version" in locations
    assert "directory-manifest.yaml:$.nodes" in locations


def test_directory_rejects_unlisted_and_unsupported_files(tmp_path: Path) -> None:
    yaml_directory, _ = _manifest_directory(tmp_path)
    _write_yaml(yaml_directory / "surprise.yaml", {"schema_version": "1", "nodes": []})
    (yaml_directory / "notes.json").write_text("{}", encoding="utf-8")

    report = validate_intermediary_yaml(yaml_directory)
    assert report.valid is False
    assert {(finding.location, finding.rule) for finding in report.findings} >= {
        ("surprise.yaml", "unlisted_file"),
        ("notes.json", "unsupported_file"),
    }


def test_directory_rejects_missing_listed_file(tmp_path: Path) -> None:
    yaml_directory, _ = _manifest_directory(tmp_path)
    (yaml_directory / "nodes-a.yaml").unlink()

    assert "missing_file" in _rules(yaml_directory)


def test_manifest_rejects_duplicate_and_cross_collection_paths(tmp_path: Path) -> None:
    yaml_directory, _ = _manifest_directory(tmp_path)
    _write_yaml(
        tmp_path / "directory-manifest.yaml",
        {
            "schema_version": "1",
            "logical_identities": "identities.yaml",
            "nodes": ["nodes.yaml", "nodes.yaml"],
        },
    )

    report = validate_intermediary_yaml(yaml_directory)
    assert report.valid is False
    assert any("unique" in finding.message for finding in report.findings)

    _write_yaml(
        tmp_path / "directory-manifest.yaml",
        {
            "schema_version": "1",
            "logical_identities": "shared.yaml",
            "nodes": ["shared.yaml"],
        },
    )
    report = validate_intermediary_yaml(yaml_directory)
    assert report.valid is False
    assert any("exactly once" in finding.message for finding in report.findings)


def test_manifest_rejects_absolute_and_parent_paths(tmp_path: Path) -> None:
    yaml_directory, _ = _manifest_directory(tmp_path)
    _write_yaml(
        tmp_path / "directory-manifest.yaml",
        {
            "schema_version": "1",
            "logical_identities": str((tmp_path / "outside.yaml").resolve()),
            "nodes": ["../outside.yaml"],
        },
    )

    report = validate_intermediary_yaml(yaml_directory)
    assert report.valid is False
    assert sum(finding.rule == "invalid_collection_path" for finding in report.findings) == 2


def test_manifest_rejects_symlink_escape(tmp_path: Path) -> None:
    yaml_directory, _ = _manifest_directory(tmp_path)
    outside = tmp_path / "outside.yaml"
    _write_yaml(outside, {"schema_version": "1", "logical_identities": {}})
    (yaml_directory / "escape.yaml").symlink_to(outside)
    manifest = yaml.safe_load(
        (tmp_path / "directory-manifest.yaml").read_text(encoding="utf-8")
    )
    manifest["logical_identities"] = "escape.yaml"
    _write_yaml(tmp_path / "directory-manifest.yaml", manifest)

    assert "path_outside_directory" in _rules(yaml_directory)


def test_collection_file_rejects_mixed_or_wrong_ownership(tmp_path: Path) -> None:
    yaml_directory, payload = _manifest_directory(tmp_path)
    _write_yaml(
        yaml_directory / "identities.yaml",
        {
            "schema_version": "1",
            "logical_identities": payload["logical_identities"],
            "nodes": payload["nodes"],
        },
    )
    _write_yaml(
        yaml_directory / "nodes-a.yaml",
        {"schema_version": "1", "logical_identities": payload["logical_identities"]},
    )

    report = validate_intermediary_yaml(yaml_directory)
    assert report.valid is False
    assert sum(finding.rule == "collection_ownership" for finding in report.findings) >= 2


def test_collection_file_rejects_malformed_yaml(tmp_path: Path) -> None:
    yaml_directory, _ = _manifest_directory(tmp_path)
    (yaml_directory / "nodes-a.yaml").write_text(
        "schema_version: '1'\nnodes: [\n",
        encoding="utf-8",
    )

    report = validate_intermediary_yaml(yaml_directory)
    assert report.valid is False
    assert report.findings[0].location == "nodes-a.yaml:$"
    assert report.findings[0].rule == "yaml_syntax"


def test_collection_files_require_the_manifest_schema_version(tmp_path: Path) -> None:
    yaml_directory, payload = _manifest_directory(tmp_path)
    _write_yaml(
        yaml_directory / "nodes-a.yaml",
        {"schema_version": "3", "nodes": [payload["nodes"][0]]},
    )

    assert "conflicting_schema_version" in _rules(yaml_directory)


def test_directory_rejects_duplicate_nodes_across_node_files(tmp_path: Path) -> None:
    yaml_directory, payload = _manifest_directory(tmp_path)
    _write_yaml(
        yaml_directory / "nodes-b.yaml",
        {"schema_version": "1", "nodes": [payload["nodes"][0]]},
    )

    report = validate_intermediary_yaml(yaml_directory)
    assert report.valid is False
    assert any(finding.rule == "duplicate_definition" for finding in report.findings)


def test_build_report_lists_input_unknowns_without_enumerating_pairs() -> None:
    _, report = build_snapshot_from_yaml(VALID_EXAMPLE)

    assert report.entity_relationship_count == 1
    assert report.entity_link_count == 1
    assert report.unknown_fields == [
        'nodes["dataset_a"].entity_definitions[["customer_identity",["c1","c2","c3"]]].total',
        'nodes["dataset_b"].grain',
        'entity_relationships[["customer_identity","customer_identity"]].links[0].multiplicity',
    ]


def test_unreviewed_universe_status_is_reported_as_unknown() -> None:
    _, report = build_snapshot_from_yaml(LENDING)
    universe_gaps = [
        location for location in report.unknown_fields if location.endswith(".entity_universe")
    ]
    assert len(universe_gaps) == 2
    assert not any("lending.region].entity_definitions" in item for item in universe_gaps)
    assert report.entity_relationship_count == 6
    assert report.entity_link_count == 6


def test_open_accessor_fixture_has_stated_entity_link() -> None:
    snapshot, report = build_snapshot_from_yaml(OPEN_ACCESSOR)
    assert report.entity_relationship_count == 1
    assert report.entity_link_count == 1
    assert snapshot.entity_link_index.link_count == 1


def _stated_payload() -> dict:
    return yaml.safe_load(STATED.read_text(encoding="utf-8"))


def _stated_findings(tmp_path: Path, relationships: list) -> list[str]:
    payload = _stated_payload()
    payload["entity_relationships"] = relationships
    path = tmp_path / "catalog.yaml"
    _write_yaml(path, payload)
    return [finding.message for finding in validate_intermediary_yaml(path).findings]


def test_cross_entity_relationships_preserve_yaml_document_order(tmp_path: Path) -> None:
    payload = _stated_payload()
    payload["entity_relationships"] = list(reversed(payload["entity_relationships"]))
    path = tmp_path / "reversed.yaml"
    _write_yaml(path, payload)
    snapshot, report = build_snapshot_from_yaml(path)

    # Document order is preserved, not re-sorted by endpoints.
    hydrated = snapshot.hydrated_entity_relationships()
    assert hydrated[0].endpoints == ("employee_identity", "employee_identity")
    assert hydrated[-1].endpoints == ("calendar_day_identity", "order_identity")
    assert snapshot.entity_link_index.reading(1).relation == "reports to"
    assert snapshot.entity_link_index.reading(7).relation == "is shipped on"
    assert report.entity_relationship_count == 6
    assert report.entity_link_count == 7


def test_pivot_and_duplicate_pair_findings_carry_structured_locations(tmp_path: Path) -> None:
    payload = _stated_payload()
    payload["entity_relationships"] = [
        {
            "endpoints": ["click_identity", "impression_identity"],
            "links": [
                {
                    "relation": "is caused by",
                    "multiplicity": "many:1",
                    "match_existence": ["always", "optional"],
                    "pivots": [
                        {"node_id": "missing:ds", "definitions": [["click_id"], ["impression_id"]]},
                        {"node_id": "stated:ads.fact_click", "definitions": [["wrong"], ["impression_id"]]},
                    ],
                }
            ],
        },
        {
            "endpoints": ["click_identity", "impression_identity"],
            "links": [
                {
                    "relation": "another",
                    "multiplicity": "many:1",
                    "match_existence": ["always", "optional"],
                }
            ],
        },
    ]
    path = tmp_path / "located.yaml"
    _write_yaml(path, payload)
    report = validate_intermediary_yaml(path)
    assert report.valid is False
    locations_and_rules = {(f.location, f.rule) for f in report.findings}
    assert ("$.entity_relationships[1].endpoints", "duplicate_pair") in locations_and_rules
    assert ("$.entity_relationships[0].links[0].pivots[0].node_id", "pivot_reference") in locations_and_rules
    assert ("$.entity_relationships[0].links[0].pivots[1].definitions[0]", "pivot_reference") in locations_and_rules


def test_unordered_dataset_columns_match_pivots_and_build_cleanly(tmp_path: Path) -> None:
    payload = yaml.safe_load(VALID_EXAMPLE.read_text(encoding="utf-8"))
    payload["nodes"][0]["entity_definitions"][0]["dataset_columns"] = ["c3", "c1", "c2"]
    payload["nodes"][0]["entity_definitions"].append({
        "identity_id": "customer_identity",
        "dataset_columns": ["c2", "c1"],
        "entity_universe": "partial",
        "unique": False,
        "total": True,
        "conforms": True,
    })
    payload["entity_relationships"][0]["links"][0]["pivots"] = [
        {"node_id": "dataset_a", "definitions": [["c1", "c2", "c3"], ["c1", "c2"]]}
    ]
    path = tmp_path / "unordered-cols.yaml"
    _write_yaml(path, payload)
    report = validate_intermediary_yaml(path)
    assert report.valid is True, report.findings
    snapshot, report = build_snapshot_from_yaml(path)
    assert snapshot.entity_link_index.pivot_ordinals(1) == ((1, 2),)
    # Build report canonicalizes unordered dataset_columns so unknown locations are stable.
    assert 'nodes["dataset_a"].entity_definitions[["customer_identity",["c1","c2","c3"]]].total' in report.unknown_fields


def test_duplicate_accessor_finding_points_to_node_accessor(tmp_path: Path) -> None:
    payload = yaml.safe_load(VALID_EXAMPLE.read_text(encoding="utf-8"))
    payload["nodes"][1]["accessor"] = dict(payload["nodes"][0]["accessor"])
    path = tmp_path / "dup-accessor.yaml"
    _write_yaml(path, payload)
    report = validate_intermediary_yaml(path)
    assert report.valid is False
    assert (report.findings[0].location, report.findings[0].rule) == (
        "$.nodes[1].accessor", "duplicate_accessor",
    )


def test_cross_entity_relationships_are_optional(tmp_path: Path) -> None:
    payload = _stated_payload()
    payload.pop("entity_relationships")
    path = tmp_path / "no-rels.yaml"
    _write_yaml(path, payload)
    snapshot, report = build_snapshot_from_yaml(path)
    assert report.entity_relationship_count == 0
    assert report.entity_link_count == 0
    assert snapshot.entity_link_index.link_count == 0


def test_cross_entity_relationship_rules_reject_each_invalid_case(tmp_path: Path) -> None:
    def link(relation="is placed on", **extra):
        return {"relation": relation, "multiplicity": "unknown", "match_existence": ["unknown", "unknown"], **extra}

    def single(endpoints, links):
        return [{"endpoints": list(endpoints), "links": links}]

    cases = {
        "unknown logical entities ['missing_identity']": single(
            ["calendar_day_identity", "missing_identity"], [link()]
        ),
        "ascending lexical order": single(["order_identity", "calendar_day_identity"], [link()]),
        "at least 1 item": single(["calendar_day_identity", "order_identity"], []),
        "String should match pattern": single(["calendar_day_identity", "order_identity"], [link("   ")]),
        "is listed more than once": single(["calendar_day_identity", "order_identity"], [link()]) * 2,
        "duplicate entity link": single(
            ["calendar_day_identity", "order_identity"],
            [link("is  placed on", condition="the  order shipped"), link("is placed  on", condition="the order  shipped")],
        ),
        "reverse is not allowed on self pair": single(
            ["employee_identity", "employee_identity"],
            [link("reports to", reverse=True, labels=["reporting employee", "manager"])],
        ),
        "requires two distinct non-blank labels": single(
            ["employee_identity", "employee_identity"],
            [link("reports to")],
        ),
        "labels must be distinct": single(
            ["employee_identity", "employee_identity"],
            [link("reports to", labels=["employee", " employee "])],
        ),
        "duplicate pivot": single(
            ["click_identity", "impression_identity"],
            [link("is caused by", pivots=[
                {"node_id": "stated:ads.fact_click", "definitions": [["click_id"], ["impression_id"]]},
                {"node_id": "stated:ads.fact_click", "definitions": [["click_id"], ["impression_id"]]},
            ])],
        ),
        "unknown dataset": single(
            ["click_identity", "impression_identity"],
            [link("is caused by", pivots=[
                {"node_id": "missing:ds", "definitions": [["click_id"], ["impression_id"]]},
            ])],
        ),
        "has no entity definition": single(
            ["click_identity", "impression_identity"],
            [link("is caused by", pivots=[
                {"node_id": "stated:ads.fact_click", "definitions": [["wrong_col"], ["impression_id"]]},
            ])],
        ),
    }
    for expected, relationships in cases.items():
        messages = _stated_findings(tmp_path, relationships)
        assert any(expected in message for message in messages), (expected, messages)


def test_duplicate_link_key_keeps_case_and_treats_absent_condition_distinctly(tmp_path: Path) -> None:
    payload = _stated_payload()
    payload["entity_relationships"] = [
        {
            "endpoints": ["calendar_day_identity", "order_identity"],
            "links": [
                {"relation": "is placed on", "multiplicity": "1:many", "match_existence": ["optional", "always"]},
                # Different case is distinct.
                {"relation": "Is Placed On", "multiplicity": "1:many", "match_existence": ["optional", "always"]},
                # Same relation with condition is distinct from absent condition.
                {"relation": "is placed on", "condition": "active", "multiplicity": "1:many", "match_existence": ["optional", "always"]},
                # Same relation with reverse=true is distinct from reverse=false.
                {"relation": "is placed on", "reverse": True, "multiplicity": "many:1", "match_existence": ["always", "optional"]},
            ],
        }
    ]
    path = tmp_path / "distinct-keys.yaml"
    _write_yaml(path, payload)
    assert validate_intermediary_yaml(path).valid is True


def test_cross_entity_relationships_load_from_their_manifest_collection(tmp_path: Path) -> None:
    yaml_directory, _ = _manifest_directory(tmp_path)
    _write_yaml(
        yaml_directory / "relationships.yaml",
        {
            "schema_version": "1",
            "entity_relationships": [
                {
                    "endpoints": ["customer_identity", "customer_identity"],
                    "links": [
                        {
                            "relation": "refers",
                            "labels": ["referring customer", "referred customer"],
                            "multiplicity": "unknown",
                            "match_existence": ["optional", "optional"],
                        }
                    ],
                }
            ],
        },
    )
    manifest_path = tmp_path / "directory-manifest.yaml"
    manifest = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
    manifest["entity_relationships"] = "relationships.yaml"
    _write_yaml(manifest_path, manifest)
    definition = load_intermediary_directory(yaml_directory)
    assert [relationship.endpoints for relationship in definition.entity_relationships] == [
        ("customer_identity", "customer_identity")
    ]


def test_cross_entity_relationship_collection_must_be_a_listed_list(tmp_path: Path) -> None:
    yaml_directory, _ = _manifest_directory(tmp_path)
    _write_yaml(
        yaml_directory / "relationships.yaml",
        {"schema_version": "1", "entity_relationships": {"not": "a list"}},
    )
    assert "unlisted_file" in _rules(yaml_directory)
    manifest_path = tmp_path / "directory-manifest.yaml"
    manifest = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
    manifest["entity_relationships"] = "relationships.yaml"
    _write_yaml(manifest_path, manifest)
    assert "list_type" in _rules(yaml_directory)


def test_cross_entity_relationship_claims_are_required_and_typed(tmp_path: Path) -> None:
    base_link = {"relation": "is placed on"}
    cases = {
        "missing multiplicity": {**base_link, "match_existence": ["optional", "always"]},
        "missing match_existence": {**base_link, "multiplicity": "many:1"},
        "one match_existence value": {**base_link, "multiplicity": "many:1", "match_existence": ["always"]},
        "three match_existence values": {
            **base_link, "multiplicity": "many:1", "match_existence": ["always", "always", "always"],
        },
        "invalid multiplicity": {**base_link, "multiplicity": "one", "match_existence": ["optional", "always"]},
        "blank condition": {**base_link, "condition": "   ", "multiplicity": "many:1", "match_existence": ["optional", "always"]},
    }
    for name, link_item in cases.items():
        payload = _stated_payload()
        payload["entity_relationships"] = [
            {"endpoints": ["calendar_day_identity", "order_identity"], "links": [link_item]}
        ]
        path = tmp_path / "catalog.yaml"
        _write_yaml(path, payload)
        locations = [finding.location for finding in validate_intermediary_yaml(path).findings]
        assert locations and all(location.startswith("$.entity_relationships[0]") for location in locations), (
            name, locations,
        )


def test_other_schema_versions_are_rejected(tmp_path: Path) -> None:
    payload = _stated_payload()
    for version in ("0", "2", "5"):
        payload["schema_version"] = version
        path = tmp_path / "catalog.yaml"
        _write_yaml(path, payload)
        report = validate_intermediary_yaml(path)
        assert report.valid is False
        assert any("schema_version" in finding.location for finding in report.findings)


def test_build_report_locates_unknown_cross_entity_claims() -> None:
    _, report = build_snapshot_from_yaml(STATED)
    assert [item for item in report.unknown_fields if item.startswith("entity_relationships")] == [
        'entity_relationships[["employee_identity","employee_identity"]].links[0].match_existence.0',
    ]
