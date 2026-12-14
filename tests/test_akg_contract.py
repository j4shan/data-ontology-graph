import copy
import json
from pathlib import Path

import pytest
import yaml

from data_ontology_graph.akg import akg_json_schema, check_document, load_payload
from data_ontology_graph.akg.cli import main
from data_ontology_graph.akg.resolve import ServiceSource, YamlSource, dispatcher_call, resolve_document
from data_ontology_graph.rpc.protocol import JsonRpcDispatcher
from data_ontology_graph.service.contracts import EntityLinksRequest
from testkit import FIXTURES, SCHEMAS, STATED, service_of


SCHEMA = SCHEMAS / "akg.schema.json"
SKILL_SCHEMA = Path(__file__).resolve().parents[1] / "skills" / "query-graph-api" / "references" / "akg.schema.json"
LENDING = FIXTURES / "lending"
VALID = ["akg-single.json", "akg-disjoint.json", "akg-data-gap.json"]
CASES = yaml.safe_load((LENDING / "akg-check-cases.yaml").read_text(encoding="utf-8"))["cases"]


def _payload(name: str) -> dict:
    return json.loads((LENDING / name).read_text(encoding="utf-8"))


def _apply(document: dict, case: dict) -> dict:
    document = copy.deepcopy(document)
    for operation in ("delete", "set", "rename"):
        if operation not in case:
            continue
        change = case[operation]
        path = change if operation == "delete" else change["path"]
        parent = document
        for key in path[:-1] if operation != "rename" else path:
            parent = parent[key]
        if operation == "delete":
            del parent[path[-1]]
        elif operation == "set":
            parent[path[-1]] = change["value"]
        else:
            parent[change["to"]] = parent.pop(change["from"])
    return document


def test_source_controlled_schema_matches_model_and_skill_mirror() -> None:
    expected = akg_json_schema()
    assert json.loads(SCHEMA.read_text(encoding="utf-8")) == expected
    assert SKILL_SCHEMA.read_text(encoding="utf-8") == SCHEMA.read_text(encoding="utf-8")


def test_schema_is_self_contained() -> None:
    text = json.dumps(akg_json_schema())
    assert "intermediary.schema.json" not in text
    assert set(akg_json_schema()["required"]) == {"status", "resolution", "question", "logical", "physical"}


@pytest.mark.parametrize("name", VALID)
def test_valid_fixtures_have_no_findings(name: str) -> None:
    payload, findings = load_payload(LENDING / name)
    assert findings == []
    assert check_document(payload, final=True) == []


@pytest.mark.parametrize("case", CASES, ids=[case["case"] for case in CASES])
def test_each_check_case_reports_its_rule_and_severity(case: dict) -> None:
    findings = check_document(_apply(_payload(case["base"]), case), final=case.get("final", False))
    assert [(finding.rule, finding.severity) for finding in findings] == [
        (case["expected"], case["severity"])
    ]
    if "location" in case:
        assert findings[0].location == case["location"]


def test_parse_error_is_one_located_error(tmp_path: Path) -> None:
    broken = tmp_path / "akg.json"
    broken.write_text('{"status": "draft",\n  "question": }', encoding="utf-8")
    payload, findings = load_payload(broken)
    assert payload is None
    assert [(finding.rule, finding.severity, finding.line) for finding in findings] == [
        ("parse_error", "error", 2)
    ]


def test_yaml_documents_load_like_json(tmp_path: Path) -> None:
    source = tmp_path / "akg.yaml"
    source.write_text(yaml.safe_dump(_payload("akg-single.json")), encoding="utf-8")
    payload, findings = load_payload(source)
    assert findings == [] and check_document(payload) == []


LOAN_EDGE = "D1-D9"
LOAN_EDGE_AT = f"$.physical.edges['D9',{LOAN_EDGE!r}]"


def test_duplicate_edge_entity_link_pivot_and_dataset_are_reported() -> None:
    payload = _payload("akg-single.json")
    payload["physical"]["edges"].append(copy.deepcopy(payload["physical"]["edges"][0]))
    payload["physical"]["pivots"].append(copy.deepcopy(payload["physical"]["pivots"][0]))
    payload["physical"]["datasets"].append(copy.deepcopy(payload["physical"]["datasets"][0]))
    payload["logical"]["entities"].append(copy.deepcopy(payload["logical"]["entities"][0]))
    payload["logical"]["links"].append(copy.deepcopy(payload["logical"]["links"][0]))
    rules = {finding.rule for finding in check_document(payload)}
    assert {
        "duplicate_edge",
        "duplicate_pivot",
        "duplicate_dataset",
        "duplicate_entity",
        "duplicate_link",
    } <= rules


def _source(kind: str, service):
    if kind == "service":
        return ServiceSource(dispatcher_call(JsonRpcDispatcher(service)))
    return YamlSource.load(LENDING / "catalog.yaml")


@pytest.mark.parametrize("name", VALID)
@pytest.mark.parametrize("source", ["service", "yaml"])
def test_valid_fixtures_resolve_against_service_and_yaml(name: str, source: str, lending_service) -> None:
    assert resolve_document(_payload(name), _source(source, lending_service)) == []


@pytest.mark.parametrize("source", ["service", "yaml"])
def test_changed_claim_is_one_mismatch_at_its_position(source: str, lending_service) -> None:
    graph = _source(source, lending_service)
    findings = resolve_document(_payload("akg-changed-claim.json"), graph)
    assert [(finding.location, finding.rule) for finding in findings] == [
        (f"{LOAN_EDGE_AT}.match_existence", "graph_mismatch")
    ]
    assert "document has 'optional', graph has 'always'" in findings[0].message


def test_wrong_from_definition_id_is_detected_by_resolution(lending_service) -> None:
    payload = _payload("akg-single.json")
    payload["physical"]["pivots"] = []
    for dataset in payload["physical"]["datasets"]:
        dataset.pop("entity_definitions", None)
    payload["physical"]["edges"][0]["from_definition_id"] = "D1"
    payload["physical"]["edges"][0]["to_definition_id"] = "D9"
    assert check_document(payload, final=True) == []
    findings = resolve_document(payload, _source("service", lending_service))
    locations = [(finding.location, finding.rule) for finding in findings]
    assert ("$.physical.edges['D1','D1-D9'].from_definition_id", "graph_mismatch") in locations


def test_logical_layer_mismatches_and_pivot_mismatch_resolve(lending_service) -> None:
    payload = _payload("akg-single.json")
    payload["logical"]["entities"][0]["name"] = "Wrong Name"
    payload["logical"]["links"][0]["multiplicity"] = "1:1"
    payload["physical"]["pivots"][0]["to_definition"]["id"] = "D8"
    findings = resolve_document(payload, _source("service", lending_service))
    assert [(finding.location, finding.rule) for finding in findings] == [
        ("$.logical.entities['loan_identity'].name", "graph_mismatch"),
        ("$.logical.links['L3':reverse].multiplicity", "graph_mismatch"),
        ("$.physical.pivots['L3':reverse,'sqlite:lending.loan','D8','D8']", "graph_mismatch"),
    ]


def test_multi_link_conditional_self_pair_and_gap_link_citations_resolve() -> None:
    stated_service = service_of(STATED)
    order_groups = stated_service.get_entity_links(
        EntityLinksRequest(
            identity_id="order_identity",
            detail="full",
            target_identity_ids=["calendar_day_identity"],
        )
    ).model_dump(mode="json")["groups"]
    order_links = order_groups[0]["links"]
    placed = next(item for item in order_links if item["relation"] == "is placed on")
    shipped = next(item for item in order_links if item["relation"] == "is shipped on")

    emp_groups = stated_service.get_entity_links(
        EntityLinksRequest(
            identity_id="employee_identity",
            detail="full",
            target_identity_ids=["employee_identity"],
        )
    ).model_dump(mode="json")["groups"]
    emp_fwd = next(item for item in emp_groups[0]["links"] if item["reading"] == "forward")
    emp_rev = next(item for item in emp_groups[0]["links"] if item["reading"] == "reverse")

    click_groups = stated_service.get_entity_links(
        EntityLinksRequest(
            identity_id="click_identity",
            detail="full",
            target_identity_ids=["impression_identity"],
        )
    ).model_dump(mode="json")["groups"]
    click_imp = click_groups[0]["links"][0]
    click_pivot = click_imp["pivots"][0]

    fact_click = stated_service.get_dataset(node_id="stated:ads.fact_click", detail="full").model_dump(mode="json")

    payload = {
        "status": "draft",
        "resolution": "unresolved",
        "question": "Order placement vs shipment dates, employee reporting hierarchy, and click causes.",
        "logical": {
            "entities": [
                {"identity_id": "order_identity", "name": "Order"},
                {"identity_id": "calendar_day_identity", "name": "Calendar day"},
                {"identity_id": "employee_identity", "name": "Employee"},
                {"identity_id": "click_identity", "name": "Click"},
                {"identity_id": "impression_identity", "name": "Impression"},
            ],
            "links": [
                {
                    "from_identity_id": "order_identity",
                    "to_identity_id": "calendar_day_identity",
                    **{k: v for k, v in placed.items() if k != "pivots"},
                    "realizing_node_ids": [],
                },
                {
                    "from_identity_id": "order_identity",
                    "to_identity_id": "calendar_day_identity",
                    **{k: v for k, v in shipped.items() if k != "pivots"},
                    "realizing_node_ids": [],
                },
                {
                    "from_identity_id": "employee_identity",
                    "to_identity_id": "employee_identity",
                    **{k: v for k, v in emp_fwd.items() if k != "pivots"},
                    "realizing_node_ids": [],
                },
                {
                    "from_identity_id": "employee_identity",
                    "to_identity_id": "employee_identity",
                    **{k: v for k, v in emp_rev.items() if k != "pivots"},
                    "realizing_node_ids": [],
                },
                {
                    "from_identity_id": "click_identity",
                    "to_identity_id": "impression_identity",
                    **{k: v for k, v in click_imp.items() if k != "pivots"},
                    "realizing_node_ids": ["stated:ads.fact_click"],
                },
            ],
        },
        "physical": {
            "datasets": [
                {
                    "node_id": fact_click["node_id"],
                    "qualified_name": fact_click["qualified_name"],
                    "description": fact_click["description"],
                    "accessor": fact_click["accessor"],
                    "grain": {"columns": fact_click["grain"]["columns"]},
                    "columns": fact_click["columns"],
                    "entity_definitions": fact_click["entity_definitions"],
                }
            ],
            "pivots": [
                {
                    "entity_link_id": click_imp["entity_link_id"],
                    "reading": click_imp["reading"],
                    "node_id": click_pivot["node_id"],
                    "from_definition": click_pivot["from_definition"],
                    "to_definition": click_pivot["to_definition"],
                }
            ],
            "edges": [],
        },
        "unresolved_reasons": ["No dataset realizes order-to-calendar_day or employee self-links."],
        "gaps": {
            "emp-unknown": {
                "kind": "metadata_unknown",
                "description": "Whether every reporting employee has a manager is unknown.",
                "logical_links": [
                    {
                        "from_identity_id": "employee_identity",
                        "to_identity_id": "employee_identity",
                        "entity_link_id": emp_fwd["entity_link_id"],
                        "reading": "forward",
                    }
                ],
            }
        },
    }

    source = ServiceSource(dispatcher_call(JsonRpcDispatcher(stated_service)))
    assert check_document(payload, final=True) == []
    assert resolve_document(payload, source) == []

    # Omitting a non-null catalog condition is caught as graph_mismatch.
    omitted_cond = copy.deepcopy(payload)
    omitted_cond["logical"]["links"][1].pop("condition")
    assert [(f.location, f.rule) for f in resolve_document(omitted_cond, source)] == [
        (f"$.logical.links[{shipped['entity_link_id']!r}:reverse].condition", "graph_mismatch")
    ]

    # Omitting non-empty catalog unknown_fields on a link is caught as graph_mismatch.
    omitted_unk = copy.deepcopy(payload)
    omitted_unk["logical"]["links"][2].pop("unknown_fields")
    assert [(f.location, f.rule) for f in resolve_document(omitted_unk, source)] == [
        (f"$.logical.links[{emp_fwd['entity_link_id']!r}:forward].unknown_fields", "graph_mismatch")
    ]

    # Invalid gap link citation is caught during resolution.
    bad_gap_link = copy.deepcopy(payload)
    bad_gap_link["gaps"]["emp-unknown"]["logical_links"][0]["entity_link_id"] = "L999"
    assert [(f.location, f.rule) for f in resolve_document(bad_gap_link, source)] == [
        ("$.gaps['emp-unknown'].logical_links[0]", "unknown_element")
    ]

    # Omitted from_label on a self-pair reading and flipped reversed_relation are caught.
    bad_label = copy.deepcopy(payload)
    bad_label["logical"]["links"][2].pop("from_label")
    bad_label["logical"]["links"][0]["reversed_relation"] = not placed["reversed_relation"]
    bad_label["logical"]["links"][0]["relation"] = "wrong verb"
    assert [(f.location, f.rule) for f in resolve_document(bad_label, source)] == [
        (f"$.logical.links[{placed['entity_link_id']!r}:reverse].relation", "graph_mismatch"),
        (f"$.logical.links[{placed['entity_link_id']!r}:reverse].reversed_relation", "graph_mismatch"),
        (f"$.logical.links[{emp_fwd['entity_link_id']!r}:forward].from_label", "graph_mismatch"),
    ]

    # Gap citing a valid (entity_link_id, reading) NOT present in logical.links still resolves cleanly.
    gap_only_link = copy.deepcopy(payload)
    gap_only_link["logical"]["links"] = [
        item for item in gap_only_link["logical"]["links"] if item["entity_link_id"] != emp_fwd["entity_link_id"]
    ]
    assert resolve_document(gap_only_link, source) == []
    gap_only_link["gaps"]["emp-unknown"]["logical_links"][0]["reading"] = "reverse"
    # Reverse reading ALSO exists on the self-pair, so still resolves cleanly:
    assert resolve_document(gap_only_link, source) == []
    # But a gap referencing an unknown entity endpoint fails resolution:
    gap_only_link["gaps"]["missing-ent"] = {
        "kind": "missing_link",
        "description": "Missing entity",
        "logical_links": [{"from_identity_id": "employee_identity", "to_identity_id": "ghost_identity"}],
    }
    assert [(f.location, f.rule) for f in resolve_document(gap_only_link, source)] == [
        ("$.gaps['missing-ent'].logical_links[0].to_identity_id", "unknown_element")
    ]


def test_resolution_requires_from_definition_id_and_checks_from_columns_order(lending_service) -> None:
    payload = _payload("akg-single.json")
    payload["physical"]["edges"][0].pop("from_definition_id")
    findings = resolve_document(payload, _source("service", lending_service))
    assert [(f.location, f.rule) for f in findings] == [
        ("$.physical.edges['D1-D9'].from_definition_id", "missing_definition_id")
    ]

    # Composite relationship with reversed from_columns is caught via directed edge label.
    from data_ontology_graph.builder import build_snapshot_from_yaml
    from data_ontology_graph.service.read import GraphReadService

    comp_yaml = {
        "schema_version": "1",
        "logical_identities": {"cust": {"name": "Customer"}},
        "nodes": [
            {
                "node_id": "ds_a",
                "qualified_name": "db.a",
                "accessor": {"kind": "sqlite", "endpoint": "e1"},
                "grain": {"columns": ["c1", "c2"]},
                "columns": [{"name": "c1"}, {"name": "c2"}],
                "entity_definitions": [{
                    "identity_id": "cust",
                    "dataset_columns": ["c1", "c2"],
                    "entity_universe": "complete",
                    "unique": True,
                    "total": True,
                    "conforms": True,
                }],
            },
            {
                "node_id": "ds_b",
                "qualified_name": "db.b",
                "accessor": {"kind": "sqlite", "endpoint": "e2"},
                "grain": {"columns": ["d1", "d2"]},
                "columns": [{"name": "d1"}, {"name": "d2"}],
                "entity_definitions": [{
                    "identity_id": "cust",
                    "dataset_columns": ["d1", "d2"],
                    "entity_universe": "complete",
                    "unique": True,
                    "total": True,
                    "conforms": True,
                }],
            },
        ],
    }
    import tempfile
    with tempfile.TemporaryDirectory() as tmpdir:
        cat_path = Path(tmpdir) / "catalog.yaml"
        cat_path.write_text(yaml.safe_dump(comp_yaml), encoding="utf-8")
        comp_snap, _ = build_snapshot_from_yaml(cat_path)
    comp_svc = GraphReadService(comp_snap)
    comp_doc = {
        "status": "draft",
        "resolution": "unresolved",
        "question": "Composite edge order check",
        "logical": {"entities": [{"identity_id": "cust", "name": "Customer"}], "links": []},
        "physical": {
            "datasets": [],
            "edges": [
                {
                    "edge_id": "D1-D2",
                    "identity_id": "cust",
                    "from_node_id": "ds_a",
                    "from_definition_id": "D1",
                    "from_columns": ["c2", "c1"],
                    "to_node_id": "ds_b",
                    "to_definition_id": "D2",
                    "to_columns": ["d1", "d2"],
                    "multiplicity": "1:1",
                    "match_existence": "always",
                    "reverse_multiplicity": "1:1",
                    "reverse_match_existence": "always",
                }
            ],
        },
        "unresolved_reasons": ["Testing column-order resolution check."],
    }
    comp_findings = resolve_document(comp_doc, ServiceSource(dispatcher_call(JsonRpcDispatcher(comp_svc))))
    assert ("$.physical.edges['D1','D1-D2'].from_columns", "graph_mismatch") in [
        (f.location, f.rule) for f in comp_findings
    ]


def test_resolution_chunks_over_50_targets_and_handles_detail_omitted_and_grain_kind(lending_service) -> None:
    # 1. Verify >50 target chunking & fallback error preservation with a stub GraphCall.
    calls: list[tuple[str, dict]] = []

    def stub_call(method: str, params: dict) -> dict:
        calls.append((method, params))
        if method == "graph.get_entity_definitions":
            if params["identity_id"] == "ghost":
                return {"jsonrpc": "2.0", "id": 1, "error": {"code": -32004, "message": "unknown entity 'ghost'"}}
            return {
                "jsonrpc": "2.0",
                "id": 1,
                "result": {
                    "snapshot": {"api_version": "1", "version": "v1"},
                    "identity_id": params["identity_id"],
                    "name": params["identity_id"],
                    "description": "",
                    "synonyms": [],
                    "detail_omitted": True,
                },
            }
        if method == "graph.get_entity_links":
            targets = params["target_identity_ids"]
            assert len(targets) <= 50 and params["detail"] == "full"
            if "ghost" in targets:
                return {"jsonrpc": "2.0", "id": 1, "error": {"code": -32004, "message": "unknown entity 'ghost'"}}
            groups = []
            for idx, tgt in enumerate(targets, start=1):
                groups.append({
                    "identity_id": tgt,
                    "name": tgt,
                    "link_count": 1,
                    "links": [{
                        "entity_link_id": f"L{int(tgt[1:])}",
                        "reading": "forward",
                        "relation": "relates to",
                        "reversed_relation": False,
                        "condition": None,
                        "from_label": None,
                        "to_label": None,
                        "multiplicity": "1:1",
                        "match_existence": "always",
                        "reverse_match_existence": "always",
                        "unknown_fields": [],
                        "pivots": [],
                    }],
                })
            return {
                "jsonrpc": "2.0",
                "id": 1,
                "result": {"snapshot": {"api_version": "1", "version": "v1"}, "groups": groups},
            }
        if method == "graph.snapshot_info":
            return {"jsonrpc": "2.0", "id": 1, "result": {"api_version": "1", "version": "v1"}}
        raise AssertionError(f"unexpected method {method}")

    targets_55 = [f"t{i}" for i in range(1, 56)]
    big_doc = {
        "status": "draft",
        "resolution": "unresolved",
        "question": "Many targets",
        "logical": {
            "entities": [{"identity_id": "src", "name": "src"}] + [{"identity_id": t, "name": t} for t in targets_55],
            "links": [
                {
                    "from_identity_id": "src",
                    "to_identity_id": t,
                    "entity_link_id": f"L{i}",
                    "reading": "forward",
                    "relation": "relates to",
                    "reversed_relation": False,
                    "multiplicity": "1:1",
                    "match_existence": "always",
                    "reverse_match_existence": "always",
                    "realizing_node_ids": [],
                }
                for i, t in enumerate(targets_55, start=1)
            ],
        },
        "physical": {"datasets": [], "edges": []},
        "unresolved_reasons": ["No physical datasets."],
    }
    assert resolve_document(big_doc, ServiceSource(stub_call)) == []
    link_calls = [p["target_identity_ids"] for m, p in calls if m == "graph.get_entity_links"]
    assert [len(c) for c in link_calls] == [50, 5]

    # Single unknown target among valid targets preserves valid resolutions and surfaces the real RPC error.
    mixed_doc = copy.deepcopy(big_doc)
    mixed_doc["logical"]["entities"] = [{"identity_id": "src", "name": "src"}, {"identity_id": "t1", "name": "t1"}]
    mixed_doc["logical"]["links"] = [
        mixed_doc["logical"]["links"][0],
        {**mixed_doc["logical"]["links"][0], "to_identity_id": "ghost", "entity_link_id": "L99"},
    ]
    mixed_findings = resolve_document(mixed_doc, ServiceSource(stub_call))
    assert [(f.location, f.rule) for f in mixed_findings] == [
        ("$.logical.links['L99':forward]", "unknown_element")
    ]
    assert "unknown entity 'ghost'" in mixed_findings[0].message

    # 2. Flipped grain kind ('unknown' vs known) and realizing_node_ids membership mismatch on real lending service.
    bad_grain_and_real = _payload("akg-single.json")
    bad_grain_and_real["physical"]["datasets"][0]["grain"] = "unknown"
    bad_grain_and_real["logical"]["links"][0]["realizing_node_ids"] = ["sqlite:lending.region"]
    res_findings = resolve_document(bad_grain_and_real, _source("service", lending_service))
    assert ("$.physical.datasets['sqlite:lending.loan'].grain", "graph_mismatch") in [
        (f.location, f.rule) for f in res_findings
    ]
    assert ("$.logical.links['L3':reverse].realizing_node_ids[0]", "graph_mismatch") in [
        (f.location, f.rule) for f in res_findings
    ]

    # 3. Real service with entity_definition_threshold=1 (detail_omitted=True) resolves entity header cleanly.
    from data_ontology_graph.service.read import GraphReadService
    from testkit import LENDING as LENDING_FIXTURE, snapshot_of

    low_thresh_svc = GraphReadService(snapshot_of(LENDING_FIXTURE), entity_definition_threshold=1)
    assert resolve_document(_payload("akg-single.json"), _source("service", low_thresh_svc)) == []


@pytest.mark.parametrize("edge_id", ["D10-D2", "D1-D9\n", "D1-D" + "9" * 5000, " D1-D9"])
def test_a_malformed_edge_id_is_an_edge_key_finding(edge_id: str) -> None:
    payload = _payload("akg-single.json")
    payload["physical"]["edges"][0]["edge_id"] = edge_id
    assert "edge_key" in [finding.rule for finding in check_document(payload)]


def test_unknown_dataset_column_and_changed_field_are_reported(lending_service) -> None:
    payload = _payload("akg-data-gap.json")
    payload["physical"]["datasets"].append({
        "node_id": "sqlite:lending.branch",
        "qualified_name": "lending.main.branch",
        "accessor": {"kind": "sqlite", "endpoint": "/srv/fixtures/lending.sqlite"},
        "grain": "unknown",
    })
    loan = payload["physical"]["datasets"][0]
    loan["columns"].append({"name": "principal"})
    first = loan["columns"][0]["name"]
    loan["columns"][0]["description"] = "changed"
    loan["description"] = "changed"
    loan["grain"]["description"] = "changed grain"
    loan["entity_definitions"][0]["entity_universe"] = "complete"
    locations = [
        (finding.location, finding.rule)
        for finding in resolve_document(payload, _source("service", lending_service))
    ]
    assert locations == [
        ("$.physical.datasets['sqlite:lending.loan'].description", "graph_mismatch"),
        ("$.physical.datasets['sqlite:lending.loan'].grain.description", "graph_mismatch"),
        (f"$.physical.datasets['sqlite:lending.loan'].columns[{first!r}].description", "graph_mismatch"),
        ("$.physical.datasets['sqlite:lending.loan'].columns['principal']", "unknown_element"),
        (
            "$.physical.datasets['sqlite:lending.loan'].entity_definitions['loan_identity', ['loan_id']]"
            ".entity_universe",
            "graph_mismatch",
        ),
        ("$.physical.datasets['sqlite:lending.branch']", "unknown_element"),
    ]


def test_grain_without_description_resolves_cleanly(lending_service) -> None:
    payload = _payload("akg-single.json")
    for dataset in payload["physical"]["datasets"]:
        dataset["grain"].pop("description", None)
    assert check_document(payload, final=True) == []
    assert resolve_document(payload, _source("service", lending_service)) == []


@pytest.mark.parametrize(("source", "expected"), [
    ("service", ["$.graph.snapshot.api_version", "$.graph.snapshot.version"]),
    ("yaml", ["$.graph.snapshot.api_version"]),
])
def test_socket_resolution_reports_another_snapshot_version(source, expected, lending_service) -> None:
    payload = _payload("akg-single.json")
    payload["graph"] = {"snapshot": {"api_version": "0", "version": "2000-01-01T00:00:00Z"}}
    rules = [finding.location for finding in resolve_document(payload, _source(source, lending_service))]
    assert rules == expected


def test_cli_check_and_finalize(lending_socket: Path, tmp_path: Path, capsys) -> None:
    draft = tmp_path / "akg.json"
    draft.write_text((LENDING / "akg-single.json").read_text(encoding="utf-8"), encoding="utf-8")
    catalog = str(LENDING / "catalog.yaml")
    assert main(["check", str(LENDING / "akg-changed-claim.json")]) == 0
    assert main(["check", str(LENDING / "akg-changed-claim.json"), "--yaml", catalog]) == 1
    assert main(["finalize", str(draft), "--socket", str(lending_socket)]) == 0
    assert json.loads(draft.read_text(encoding="utf-8"))["status"] == "final"
    output = capsys.readouterr().out
    assert "[graph_mismatch]" in output and f"{draft}: final" in output


def test_finalize_refuses_dangling_reference(tmp_path: Path) -> None:
    payload = _payload("akg-data-gap.json")
    payload["physical"]["datasets"] = [
        d for d in payload["physical"]["datasets"] if d["node_id"] != "sqlite:lending.region"
    ]
    draft = tmp_path / "akg.json"
    draft.write_text(json.dumps(payload), encoding="utf-8")
    assert main(["check", str(draft)]) == 0
    assert main(["finalize", str(draft), "--yaml", str(LENDING / "catalog.yaml")]) == 1
    assert json.loads(draft.read_text(encoding="utf-8"))["status"] == "draft"


def test_transformation_sql_closure_and_unknown_safety_gates() -> None:
    payload = _payload("akg-single.json")
    # Unclosed column is rejected
    bad_col = copy.deepcopy(payload)
    bad_col["transformation"]["sql"] = "SELECT l.nonexistent FROM loan AS l"
    bad_col["transformation"]["join_proofs"] = []
    assert "unclosed_column" in {f.rule for f in check_document(bad_col)}

    # Unbound :param is rejected; bound :param passes
    param_doc = copy.deepcopy(payload)
    param_doc["transformation"]["sql"] = (
        "SELECT l.loan_id, a.account_id, r.region_id, r.region_name "
        "FROM loan AS l "
        "INNER JOIN account AS a ON l.account_id = a.account_id "
        "INNER JOIN region AS r ON a.region_id = r.region_id "
        "WHERE r.region_name = :target_region"
    )
    param_doc["transformation"]["join_proofs"] = [
        {"cte": "final", "left": "l", "right": "a", "proof": "direct_edge", "edge_id": "D1-D9"},
        {"cte": "final", "left": "a", "right": "r", "proof": "direct_edge", "edge_id": "D2-D10"},
    ]
    param_doc["transformation"]["cte_grains"] = [{"cte": "final", "keys": ["loan_id"]}]
    assert "unbound_param" in {f.rule for f in check_document(param_doc)}
    param_doc["transformation"]["param_bindings"] = [
        {"param": ":target_region", "meaning": "Target region filter"}
    ]
    assert check_document(param_doc, final=True) == []

    # Additive aggregation over unknown multiplicity is rejected
    unk_mult = copy.deepcopy(payload)
    unk_mult["physical"]["edges"][0]["multiplicity"] = "unknown"
    assert "unknown_multiplicity_aggregation" in {f.rule for f in check_document(unk_mult)}

    # Additive aggregation over unknown dataset grain is rejected
    unk_grain = copy.deepcopy(payload)
    unk_grain["physical"]["datasets"][0]["grain"] = "unknown"
    assert "unknown_grain_aggregation" in {f.rule for f in check_document(unk_grain)}

    # Additive aggregation over conformed_identity with unique='unknown' through pass-through CTE is rejected
    conformed = copy.deepcopy(payload)
    conformed["physical"]["datasets"][0]["entity_definitions"][1]["unique"] = "unknown"
    conformed["transformation"]["sql"] = (
        "WITH l_pass AS (SELECT loan_id, account_id FROM loan), "
        "a_pass AS (SELECT account_id, region_id FROM account) "
        "SELECT COUNT(l_pass.loan_id) AS n FROM l_pass JOIN a_pass ON l_pass.account_id = a_pass.account_id"
    )
    conformed["transformation"]["join_proofs"] = [
        {
            "cte": "final",
            "left": "l_pass",
            "right": "a_pass",
            "proof": "conformed_identity",
            "identity_id": "account_identity",
        }
    ]
    conformed["transformation"]["cte_grains"] = [{"cte": "final", "keys": []}]
    conformed["transformation"]["outputs"] = [{"name": "total", "cte": "final", "grain": []}]
    assert "unknown_multiplicity_aggregation" in {f.rule for f in check_document(conformed)}

    # Unresolved document forbids transformation
    bad_unres = copy.deepcopy(_payload("akg-data-gap.json"))
    bad_unres["transformation"] = payload["transformation"]
    assert "forbidden_transformation" in {f.rule for f in check_document(bad_unres)}


def test_offline_phase3_rules_and_finalize_warning_promotion() -> None:
    payload = _payload("akg-single.json")

    # Conditional link satisfied by pivot usage.note passes finalize
    cond_ok = copy.deepcopy(payload)
    cond_ok["logical"]["links"][0]["condition"] = "the loan is active"
    cond_ok["physical"]["pivots"][0]["usage"] = {"note": "All rows in loan are active contracts."}
    assert check_document(cond_ok, final=True) == []

    # Inconsistent dual readings of the same entity_link_id are rejected
    bad_dual = copy.deepcopy(payload)
    bad_dual["logical"]["links"].append({
        "from_identity_id": "account_identity",
        "to_identity_id": "loan_identity",
        "entity_link_id": "L3",
        "reading": "forward",
        "relation": "repays",
        "reversed_relation": True,  # contradicts reverse reading's reversed_relation=True
        "multiplicity": "1:many",
        "match_existence": "optional",
        "reverse_match_existence": "always",
        "realizing_node_ids": ["sqlite:lending.loan"],
    })
    assert "inconsistent_link_readings" in {f.rule for f in check_document(bad_dual)}

    # Out-of-order grain columns when C<n> IDs establish position order are rejected
    bad_order = copy.deepcopy(payload)
    bad_order["physical"]["datasets"][0]["grain"]["columns"] = ["account_id", "loan_id"]
    assert "column_position_order" in {f.rule for f in check_document(bad_order)}

    # Dead column warns in draft and blocks finalize
    dead_col = copy.deepcopy(payload)
    dead_col["physical"]["datasets"][0]["columns"].append({"id": "C14", "name": "amount"})
    draft_findings = check_document(dead_col, final=False)
    final_findings = check_document(dead_col, final=True)
    assert [(f.rule, f.severity) for f in draft_findings] == [("unused_column", "warning")]
    assert [(f.rule, f.severity) for f in final_findings] == [("unused_column", "error")]

    # Self-pair missing/identical labels and self-pivot with same definition ID are rejected
    self_doc = {
        "status": "draft",
        "resolution": "unresolved",
        "question": "Employee hierarchy",
        "logical": {
            "entities": [{"identity_id": "emp", "name": "Employee"}],
            "links": [{
                "from_identity_id": "emp",
                "to_identity_id": "emp",
                "entity_link_id": "L1",
                "reading": "forward",
                "relation": "reports to",
                "reversed_relation": False,
                "from_label": "same",
                "to_label": "same",
                "multiplicity": "many:1",
                "match_existence": "optional",
                "reverse_match_existence": "optional",
                "realizing_node_ids": ["hr:emp"],
            }],
        },
        "physical": {
            "datasets": [{
                "node_id": "hr:emp",
                "qualified_name": "hr.emp",
                "accessor": {"kind": "sqlite", "endpoint": "db"},
                "grain": {"columns": ["emp_id"]},
                "columns": [{"name": "emp_id"}, {"name": "mgr_id"}],
                "entity_definitions": [
                    {"id": "D1", "identity_id": "emp", "dataset_columns": ["emp_id"]},
                    {"id": "D2", "identity_id": "emp", "dataset_columns": ["mgr_id"]},
                ],
            }],
            "pivots": [{
                "entity_link_id": "L1",
                "reading": "forward",
                "node_id": "hr:emp",
                "from_definition": {"id": "D1", "dataset_columns": ["emp_id"]},
                "to_definition": {"id": "D1", "dataset_columns": ["emp_id"]},
            }],
            "edges": [],
        },
        "unresolved_reasons": ["Testing self-pair checks."],
    }
    self_rules = {f.rule for f in check_document(self_doc)}
    assert {"self_link_labels", "self_pivot_same_definition"} <= self_rules


def test_finalize_defaults_to_the_service_home_socket(
    lending_socket: Path, tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("DOG_SOCKET", str(lending_socket))
    draft = tmp_path / "akg.json"
    draft.write_text((LENDING / "akg-single.json").read_text(encoding="utf-8"), encoding="utf-8")
    assert main(["finalize", str(draft)]) == 0
    assert json.loads(draft.read_text(encoding="utf-8"))["status"] == "final"


def test_group_review_cycle1_hardening_invariants() -> None:
    # 1. Strict booleans reject numeric/string coercion on reversed_relation and definition claims.
    bad_bool = _payload("akg-single.json")
    bad_bool["logical"]["links"][0]["reversed_relation"] = 1
    assert any(f.rule == "bool_type" and f.severity == "error" for f in check_document(bad_bool, final=True))

    bad_def_bool = _payload("akg-single.json")
    bad_def_bool["physical"]["datasets"][0]["entity_definitions"][0]["unique"] = 1
    assert any(f.rule == "bool_type" and f.severity == "error" for f in check_document(bad_def_bool, final=True))

    # 2. LogicalLinkReference JSON Schema encodes pair-only or non-null citation oneOf.
    schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
    ref_def = schema["$defs"]["LogicalLinkReference"]
    assert "oneOf" in ref_def
    assert ref_def["properties"]["entity_link_id"]["type"] == "string"
    assert ref_def["properties"]["reading"]["type"] == "string"

    # 3. Non-query SQL statements (standalone and appended) are rejected.
    bad_stmt = _payload("akg-single.json")
    bad_stmt["transformation"]["sql"] = "DELETE FROM absent_table"
    assert any(f.rule == "unsupported_sql_statement" for f in check_document(bad_stmt))

    mixed_stmt = _payload("akg-single.json")
    mixed_stmt["transformation"]["sql"] = mixed_stmt["transformation"]["sql"] + "; DELETE FROM absent_table"
    assert any(f.rule == "unsupported_sql_statement" for f in check_document(mixed_stmt))

    # 4. SQL column closure catches unknown qualifiers, unprojected CTE cols, ambiguous unqualified cols,
    #    while permitting valid ORDER BY projection aliases.
    bad_qual = _payload("akg-single.json")
    bad_qual["transformation"]["sql"] = (
        "SELECT ghost.bogus, l.loan_id FROM loan AS l"
    )
    bad_qual["transformation"]["join_proofs"] = []
    bad_qual["transformation"]["cte_grains"] = []
    assert any(f.rule == "unclosed_column" and "ghost" in f.message for f in check_document(bad_qual))

    bad_cte_col = _payload("akg-single.json")
    bad_cte_col["transformation"]["sql"] = (
        "WITH c AS (SELECT loan_id FROM loan) SELECT c.bogus FROM c"
    )
    bad_cte_col["transformation"]["join_proofs"] = []
    bad_cte_col["transformation"]["cte_grains"] = []
    assert any(f.rule == "unclosed_column" and "bogus" in f.message for f in check_document(bad_cte_col))

    ambig_col = _payload("akg-single.json")
    ambig_col["transformation"]["sql"] = (
        "SELECT account_id FROM account AS a JOIN loan AS l ON a.account_id = l.account_id"
    )
    ambig_col["transformation"]["join_proofs"] = [
        {"cte": "final", "left": "a", "right": "l", "proof": "direct_edge", "edge_id": "D1-D9"}
    ]
    ambig_col["transformation"]["cte_grains"] = []
    assert any(f.rule == "ambiguous_column" for f in check_document(ambig_col))

    order_alias = _payload("akg-single.json")
    order_alias["transformation"]["sql"] = (
        "SELECT l.account_id, COUNT(l.loan_id) AS total_loans "
        "FROM loan AS l GROUP BY l.account_id ORDER BY total_loans DESC"
    )
    order_alias["transformation"]["join_proofs"] = []
    order_alias["transformation"]["cte_grains"] = []
    assert [f for f in check_document(order_alias) if f.rule == "unclosed_column"] == []

    # 5. Derived table (SELECT ...) AS f tracks alias scope and unknown grain.
    derived_ok = _payload("akg-single.json")
    derived_ok["transformation"]["sql"] = (
        "SELECT a.account_id, COUNT(f.loan_id) AS cnt "
        "FROM (SELECT loan_id, account_id FROM loan) AS f "
        "JOIN account AS a ON f.account_id = a.account_id "
        "GROUP BY a.account_id"
    )
    derived_ok["transformation"]["join_proofs"] = [
        {"cte": "final", "left": "f", "right": "a", "proof": "direct_edge", "edge_id": "D1-D9"}
    ]
    derived_ok["transformation"]["cte_grains"] = [{"cte": "final", "keys": ["account_id"]}]
    assert [f for f in check_document(derived_ok) if f.severity == "error"] == []

    derived_unknown = copy.deepcopy(derived_ok)
    derived_unknown["physical"]["datasets"][0]["grain"] = "unknown"
    assert any(f.rule == "unknown_grain_aggregation" for f in check_document(derived_unknown))

    # 6. DISTINCT composite key joined on a subset still propagates unknown grain; scalar total does not.
    distinct_leak = _payload("akg-single.json")
    distinct_leak["physical"]["datasets"][0]["grain"] = "unknown"
    distinct_leak["transformation"]["sql"] = (
        "WITH d AS (SELECT DISTINCT loan_id, account_id FROM loan) "
        "SELECT a.account_id, COUNT(d.loan_id) AS cnt "
        "FROM d JOIN account AS a ON d.account_id = a.account_id GROUP BY a.account_id"
    )
    distinct_leak["transformation"]["join_proofs"] = [
        {"cte": "final", "left": "d", "right": "a", "proof": "direct_edge", "edge_id": "D1-D9"}
    ]
    distinct_leak["transformation"]["cte_grains"] = []
    assert any(f.rule == "unknown_grain_aggregation" for f in check_document(distinct_leak))

    scalar_cross = _payload("akg-single.json")
    scalar_cross["physical"]["datasets"][0]["grain"] = "unknown"
    scalar_cross["transformation"]["sql"] = (
        "WITH tot AS (SELECT COUNT(loan_id) AS total_loans FROM loan) "
        "SELECT a.account_id, tot.total_loans FROM account AS a CROSS JOIN tot"
    )
    scalar_cross["transformation"]["join_proofs"] = []
    scalar_cross["transformation"]["cte_grains"] = [{"cte": "tot", "keys": []}]
    assert [f for f in check_document(scalar_cross) if f.severity == "error"] == []

    # 7. Multi-row CROSS JOIN requires a proof and triggers unknown grain gate.
    bad_cross = _payload("akg-single.json")
    bad_cross["physical"]["datasets"][0]["grain"] = "unknown"
    bad_cross["transformation"]["sql"] = (
        "SELECT COUNT(*) AS cnt FROM loan AS l CROSS JOIN account AS a"
    )
    bad_cross["transformation"]["join_proofs"] = []
    bad_cross["transformation"]["cte_grains"] = []
    cross_rules = {f.rule for f in check_document(bad_cross)}
    assert {"missing_join_proof", "unknown_grain_aggregation"} <= cross_rules

    # 8. Per-join proof matching rejects fake (a,a) count padding and misaligned direct_edge.
    fake_count = _payload("akg-single.json")
    fake_count["transformation"]["sql"] = (
        "SELECT r.region_id, COUNT(l.loan_id) AS cnt "
        "FROM account AS a "
        "LEFT JOIN loan AS l ON a.account_id = l.account_id "
        "LEFT JOIN region AS r ON a.region_id = r.region_id "
        "GROUP BY r.region_id"
    )
    fake_count["transformation"]["join_proofs"] = [
        {"cte": "final", "left": "a", "right": "l", "proof": "direct_edge", "edge_id": "D1-D9"},
        {"cte": "final", "left": "a", "right": "a", "proof": "direct_edge", "edge_id": "D1-D9"},
    ]
    fake_count["transformation"]["cte_grains"] = []
    fake_rules = {f.rule for f in check_document(fake_count)}
    assert {"invalid_join_operands", "missing_join_proof"} <= fake_rules

    wrong_edge = _payload("akg-single.json")
    wrong_edge["transformation"]["sql"] = (
        "SELECT a.account_id FROM account AS a JOIN loan AS l ON a.account_id = l.account_id"
    )
    wrong_edge["transformation"]["join_proofs"] = [
        {"cte": "final", "left": "a", "right": "l", "proof": "direct_edge", "edge_id": "D2-D10"}
    ]
    wrong_edge["transformation"]["cte_grains"] = []
    assert any(f.rule == "unaligned_direct_edge" for f in check_document(wrong_edge))

    # 9. conformed_identity requires entity_definitions evidence and known unique under additive agg.
    missing_defs = _payload("akg-single.json")
    missing_defs["physical"]["datasets"][0].pop("entity_definitions")
    missing_defs["transformation"]["sql"] = (
        "SELECT a.account_id, COUNT(l.loan_id) AS cnt "
        "FROM account AS a JOIN loan AS l ON a.account_id = l.account_id GROUP BY a.account_id"
    )
    missing_defs["transformation"]["join_proofs"] = [
        {"cte": "final", "left": "a", "right": "l", "proof": "conformed_identity", "identity_id": "account_identity"}
    ]
    missing_defs["transformation"]["cte_grains"] = []
    assert any(f.rule == "unaligned_conformed_identity" for f in check_document(missing_defs))

    omitted_unique = _payload("akg-single.json")
    omitted_unique["physical"]["datasets"][0]["entity_definitions"][1].pop("unique")
    omitted_unique["transformation"]["sql"] = (
        "SELECT a.account_id, COUNT(l.loan_id) AS cnt "
        "FROM account AS a JOIN loan AS l ON a.account_id = l.account_id GROUP BY a.account_id"
    )
    omitted_unique["transformation"]["join_proofs"] = [
        {"cte": "final", "left": "a", "right": "l", "proof": "conformed_identity", "identity_id": "account_identity"}
    ]
    omitted_unique["transformation"]["cte_grains"] = []
    assert any(f.rule == "unknown_multiplicity_aggregation" for f in check_document(omitted_unique))

    # 10. polymorphic_guard and domain_range reject nonexistent columns.
    for tag in ("polymorphic_guard", "domain_range"):
        bad_proof = _payload("akg-single.json")
        bad_proof["transformation"]["sql"] = (
            "SELECT a.account_id FROM account AS a JOIN loan AS l ON a.account_id = l.account_id"
        )
        bad_proof["transformation"]["join_proofs"] = [
            {"cte": "final", "left": "a", "right": "l", "proof": tag, "columns": ["nonexistent"]}
        ]
        bad_proof["transformation"]["cte_grains"] = []
        assert any(f.rule == "unclosed_proof_column" for f in check_document(bad_proof))

    # 11. param_bindings[].gap_id rejects untyped gaps (kind omitted).
    untyped_gap = _payload("akg-single.json")
    untyped_gap["gaps"]["untyped"] = {"description": "Missing kind."}
    untyped_gap["transformation"]["sql"] = (
        "SELECT l.loan_id FROM loan AS l WHERE l.account_id = :acc"
    )
    untyped_gap["transformation"]["join_proofs"] = []
    untyped_gap["transformation"]["cte_grains"] = []
    untyped_gap["transformation"]["param_bindings"] = [
        {"param": "acc", "meaning": "Account filter", "gap_id": "untyped"}
    ]
    assert any(f.rule == "param_binding_gap_kind" for f in check_document(untyped_gap, final=True))

    # 12. Self-pair label internal whitespace normalization and dual-reading swapped labels.
    self_ws = {
        "status": "draft",
        "resolution": "unresolved",
        "question": "Self-pair label normalization",
        "logical": {
            "entities": [{"identity_id": "emp", "name": "Employee"}],
            "links": [
                {
                    "from_identity_id": "emp",
                    "to_identity_id": "emp",
                    "entity_link_id": "L1",
                    "reading": "forward",
                    "relation": "reports to",
                    "reversed_relation": False,
                    "from_label": "line manager",
                    "to_label": "line  manager",
                    "multiplicity": "many:1",
                    "match_existence": "optional",
                    "reverse_match_existence": "optional",
                    "realizing_node_ids": [],
                }
            ],
        },
        "physical": {"datasets": [], "edges": []},
        "unresolved_reasons": ["Testing label normalization."],
    }
    assert any(f.rule == "self_link_labels" for f in check_document(self_ws))

    unswapped = copy.deepcopy(self_ws)
    unswapped["logical"]["links"][0]["to_label"] = "direct report"
    unswapped["logical"]["links"].append({
        **unswapped["logical"]["links"][0],
        "reading": "reverse",
        "reversed_relation": True,
        "multiplicity": "1:many",
        # Deliberately NOT swapping from_label/to_label.
    })
    assert any(f.rule == "inconsistent_link_readings" for f in check_document(unswapped))

    # 13. Two pivots on one dataset produce distinct finding locations.
    two_pivots = _payload("akg-single.json")
    two_pivots["physical"]["pivots"] = [
        {
            "entity_link_id": "L3",
            "reading": "reverse",
            "node_id": "sqlite:lending.loan",
            "from_definition": {"id": "D8", "dataset_columns": ["loan_id"]},
            "to_definition": {"id": "D9", "dataset_columns": ["account_id"]},
        },
        {
            "entity_link_id": "L3",
            "reading": "reverse",
            "node_id": "sqlite:lending.loan",
            "from_definition": {"id": "D8", "dataset_columns": ["loan_id"]},
            "to_definition": {"id": "D99", "dataset_columns": ["account_id"]},
        },
    ]
    p_findings = check_document(two_pivots)
    assert any("D8','D99" in f.location for f in p_findings)


def test_resolve_enforces_snapshot_consistency_and_does_not_fanout_on_cancellation() -> None:
    doc = _payload("akg-data-gap.json")

    # 1. Initial snapshot_info error fails resolution immediately.
    def failing_snap(method: str, params: dict) -> dict:
        return {"jsonrpc": "2.0", "id": 1, "error": {"code": -32603, "message": "boom"}}

    snap_err = resolve_document(doc, ServiceSource(failing_snap))
    assert [(f.location, f.rule) for f in snap_err] == [("$.graph.snapshot", "snapshot_unavailable")]

    # 2. Snapshot version switching mid-resolution reports snapshot_changed.
    def drifting_source(method: str, params: dict) -> dict:
        if method == "graph.snapshot_info":
            return {"jsonrpc": "2.0", "id": 1, "result": {"api_version": "1", "version": "2026-01-01T00:00:00Z"}}
        if method == "graph.get_entity_definitions":
            return {
                "jsonrpc": "2.0",
                "id": 1,
                "result": {
                    "snapshot": {"api_version": "1", "version": "2026-01-01T00:00:00Z"},
                    "identity_id": params["identity_id"],
                    "name": "Loan identity" if params["identity_id"] == "loan_identity" else "Region identity",
                    "description": "",
                    "synonyms": [],
                    "detail_omitted": True,
                },
            }
        if method == "graph.get_dataset":
            return {
                "jsonrpc": "2.0",
                "id": 1,
                "result": {
                    "snapshot": {"api_version": "1", "version": "2026-01-02T00:00:00Z"},
                    "node_id": params["node_id"],
                    "qualified_name": "lending.main.loan",
                    "description": "",
                    "accessor": {"kind": "sqlite", "endpoint": "/srv/fixtures/lending.sqlite"},
                    "grain": {"columns": ["loan_id"], "description": ""},
                    "columns": [],
                    "entity_definitions": [],
                    "unknown_fields": [],
                },
            }
        raise AssertionError(f"unexpected {method}")

    drift_findings = resolve_document(doc, ServiceSource(drifting_source))
    assert any(f.rule == "snapshot_changed" for f in drift_findings)

    # 3. Cooperative cancellation (-32008) on multi-target get_entity_links propagates with 1 call (no fan-out).
    link_calls = 0

    def cancelling_links(method: str, params: dict) -> dict:
        nonlocal link_calls
        if method == "graph.snapshot_info":
            return {"jsonrpc": "2.0", "id": 1, "result": {"api_version": "1", "version": "v1"}}
        if method == "graph.get_entity_definitions":
            return {
                "jsonrpc": "2.0",
                "id": 1,
                "result": {
                    "snapshot": {"api_version": "1", "version": "v1"},
                    "identity_id": params["identity_id"],
                    "name": params["identity_id"],
                    "description": "",
                    "synonyms": [],
                    "detail_omitted": True,
                },
            }
        if method == "graph.get_entity_links":
            link_calls += 1
            return {"jsonrpc": "2.0", "id": 1, "error": {"code": -32008, "message": "Request cancelled"}}
        raise AssertionError(f"unexpected {method}")

    multi_target_doc = {
        "status": "draft",
        "resolution": "unresolved",
        "question": "Cancellation test",
        "logical": {
            "entities": [
                {"identity_id": "src", "name": "src"},
                {"identity_id": "t1", "name": "t1"},
                {"identity_id": "t2", "name": "t2"},
            ],
            "links": [
                {
                    "from_identity_id": "src",
                    "to_identity_id": "t1",
                    "entity_link_id": "L1",
                    "reading": "forward",
                    "relation": "relates",
                    "reversed_relation": False,
                    "multiplicity": "1:1",
                    "match_existence": "always",
                    "reverse_match_existence": "always",
                    "realizing_node_ids": [],
                },
                {
                    "from_identity_id": "src",
                    "to_identity_id": "t2",
                    "entity_link_id": "L2",
                    "reading": "forward",
                    "relation": "relates",
                    "reversed_relation": False,
                    "multiplicity": "1:1",
                    "match_existence": "always",
                    "reverse_match_existence": "always",
                    "realizing_node_ids": [],
                },
            ],
        },
        "physical": {"datasets": [], "edges": []},
        "unresolved_reasons": ["Testing cancellation."],
    }
    cancel_findings = resolve_document(multi_target_doc, ServiceSource(cancelling_links))
    assert link_calls == 1
    assert all(f.rule == "request_cancelled" and "Request cancelled" in f.message for f in cancel_findings)


def test_group_review_cycle2_sql_and_resolver_hardening(tmp_path: Path, capsys) -> None:
    # 1. Window aggregate is NOT scalar; falsely declared scalar cte_grains fails and does not exempt CROSS JOIN.
    win_cross = _payload("akg-single.json")
    win_cross["physical"]["datasets"][0]["grain"] = "unknown"
    win_cross["transformation"]["sql"] = (
        "WITH w AS (SELECT loan_id, COUNT(*) OVER () AS n FROM loan) "
        "SELECT a.account_id, w.n FROM account AS a CROSS JOIN w"
    )
    win_cross["transformation"]["join_proofs"] = []
    win_cross["transformation"]["cte_grains"] = []
    win_rules = {f.rule for f in check_document(win_cross)}
    assert {"missing_join_proof", "unknown_grain_aggregation"} <= win_rules

    fake_scalar = _payload("akg-single.json")
    fake_scalar["physical"]["datasets"][0]["grain"] = "unknown"
    fake_scalar["transformation"]["sql"] = (
        "WITH c AS (SELECT loan_id FROM loan) "
        "SELECT a.account_id, c.loan_id FROM account AS a CROSS JOIN c"
    )
    fake_scalar["transformation"]["join_proofs"] = []
    fake_scalar["transformation"]["cte_grains"] = [{"cte": "c", "keys": []}]
    fake_scalar_rules = {f.rule for f in check_document(fake_scalar)}
    assert {"invalid_scalar_cte_grain", "missing_join_proof"} <= fake_scalar_rules

    # 2. SELECT ... INTO is rejected as non-read-only.
    select_into = _payload("akg-single.json")
    select_into["transformation"]["sql"] = "SELECT loan_id INTO copied_loans FROM loan"
    assert any(f.rule == "unsupported_sql_statement" for f in check_document(select_into))

    # 3. Unnamed DISTINCT expression and side-filter predicates do not clear unknown grain.
    unnamed_distinct = _payload("akg-single.json")
    unnamed_distinct["physical"]["datasets"][0]["grain"] = "unknown"
    unnamed_distinct["transformation"]["sql"] = (
        "WITH d AS (SELECT DISTINCT account_id, loan_id + 1 FROM loan) "
        "SELECT a.account_id, COUNT(*) AS cnt "
        "FROM d JOIN account AS a ON d.account_id = a.account_id GROUP BY a.account_id"
    )
    unnamed_distinct["transformation"]["join_proofs"] = [
        {"cte": "final", "left": "d", "right": "a", "proof": "direct_edge", "edge_id": "D1-D9"}
    ]
    unnamed_distinct["transformation"]["cte_grains"] = []
    assert any(f.rule == "unknown_grain_aggregation" for f in check_document(unnamed_distinct))

    side_filter_only = _payload("akg-single.json")
    side_filter_only["physical"]["datasets"][0]["grain"] = "unknown"
    side_filter_only["transformation"]["sql"] = (
        "WITH d AS (SELECT DISTINCT account_id, loan_id FROM loan) "
        "SELECT a.account_id, COUNT(*) AS cnt "
        "FROM d JOIN account AS a ON d.account_id = a.account_id AND d.loan_id > 0 GROUP BY a.account_id"
    )
    side_filter_only["transformation"]["join_proofs"] = [
        {"cte": "final", "left": "d", "right": "a", "proof": "direct_edge", "edge_id": "D1-D9"}
    ]
    side_filter_only["transformation"]["cte_grains"] = []
    assert any(f.rule == "unknown_grain_aggregation" for f in check_document(side_filter_only))

    # 4. Nested CTE -> derived subquery -> CTE propagates unknown grain and resolves direct_edge endpoints.
    nested_chain = _payload("akg-single.json")
    nested_chain["transformation"]["sql"] = (
        "WITH base AS (SELECT loan_id, account_id FROM loan), "
        "wrapped AS (SELECT d.loan_id, d.account_id FROM (SELECT loan_id, account_id FROM base) AS d) "
        "SELECT a.account_id, COUNT(w.loan_id) AS cnt "
        "FROM wrapped AS w JOIN account AS a ON w.account_id = a.account_id GROUP BY a.account_id"
    )
    nested_chain["transformation"]["join_proofs"] = [
        {"cte": "final", "left": "w", "right": "a", "proof": "direct_edge", "edge_id": "D1-D9"}
    ]
    nested_chain["transformation"]["cte_grains"] = []
    assert [f for f in check_document(nested_chain) if f.severity == "error"] == []

    nested_unknown = copy.deepcopy(nested_chain)
    nested_unknown["physical"]["datasets"][0]["grain"] = "unknown"
    assert any(f.rule == "unknown_grain_aggregation" for f in check_document(nested_unknown))

    # 5. Constant-derived operand (empty lineage) fails conformed_identity.
    const_conformed = _payload("akg-single.json")
    const_conformed["transformation"]["sql"] = (
        "SELECT a.account_id FROM account AS a "
        "JOIN (SELECT 1 AS account_id) AS k ON a.account_id = k.account_id"
    )
    const_conformed["transformation"]["join_proofs"] = [
        {"cte": "final", "left": "a", "right": "k", "proof": "conformed_identity", "identity_id": "account_identity"}
    ]
    const_conformed["transformation"]["cte_grains"] = []
    assert any(f.rule == "unaligned_conformed_identity" for f in check_document(const_conformed))

    # 6. direct_edge rejects ON 1 = 1 and requires separate proofs per UNION branch join.
    const_on = _payload("akg-single.json")
    const_on["transformation"]["sql"] = (
        "SELECT a.account_id FROM account AS a JOIN loan AS l ON 1 = 1"
    )
    const_on["transformation"]["join_proofs"] = [
        {"cte": "final", "left": "a", "right": "l", "proof": "direct_edge", "edge_id": "D1-D9"}
    ]
    const_on["transformation"]["cte_grains"] = []
    assert any(f.rule == "unaligned_direct_edge" for f in check_document(const_on))

    union_reuse = _payload("akg-single.json")
    union_reuse["transformation"]["sql"] = (
        "SELECT a.account_id FROM account AS a JOIN loan AS l ON a.account_id = l.account_id "
        "UNION ALL "
        "SELECT a.account_id FROM account AS a JOIN loan AS l ON 1 = 1"
    )
    union_reuse["transformation"]["join_proofs"] = [
        {"cte": "final", "left": "a", "right": "l", "proof": "direct_edge", "edge_id": "D1-D9"}
    ]
    union_reuse["transformation"]["cte_grains"] = []
    assert any(f.rule == "missing_join_proof" for f in check_document(union_reuse))

    # 7. polymorphic_guard/domain_range reject ambiguous unqualified columns and unprojected a.* columns.
    ambig_proof = _payload("akg-single.json")
    ambig_proof["transformation"]["sql"] = (
        "SELECT a.account_id FROM account AS a JOIN loan AS l ON a.account_id = l.account_id"
    )
    ambig_proof["transformation"]["join_proofs"] = [
        {"cte": "final", "left": "a", "right": "l", "proof": "domain_range", "columns": ["account_id"]}
    ]
    ambig_proof["transformation"]["cte_grains"] = []
    assert any(f.rule == "ambiguous_proof_column" for f in check_document(ambig_proof))

    qstar_proof = _payload("akg-single.json")
    qstar_proof["transformation"]["sql"] = (
        "WITH proj AS (SELECT a.* FROM account AS a JOIN loan AS l ON a.account_id = l.account_id) "
        "SELECT p.account_id FROM proj AS p JOIN region AS r ON p.region_id = r.region_id"
    )
    qstar_proof["transformation"]["join_proofs"] = [
        {"cte": "proj", "left": "a", "right": "l", "proof": "direct_edge", "edge_id": "D1-D9"},
        {"cte": "final", "left": "p", "right": "r", "proof": "polymorphic_guard", "columns": ["p.loan_id"]},
    ]
    qstar_proof["transformation"]["cte_grains"] = []
    assert any(f.rule == "unclosed_proof_column" for f in check_document(qstar_proof))

    # 8. Mixed CTE+base unqualified closure, ghost.*, multipart qualifier, and legal USING (account_id).
    mixed_bad_col = _payload("akg-single.json")
    mixed_bad_col["transformation"]["sql"] = (
        "WITH al AS (SELECT account_id, region_id FROM account) "
        "SELECT bogus_unqualified FROM al LEFT JOIN region AS r ON al.region_id = r.region_id"
    )
    mixed_bad_col["transformation"]["join_proofs"] = [
        {"cte": "final", "left": "al", "right": "r", "proof": "direct_edge", "edge_id": "D2-D10"}
    ]
    mixed_bad_col["transformation"]["cte_grains"] = []
    assert any(f.rule == "unclosed_column" and "bogus_unqualified" in f.message for f in check_document(mixed_bad_col))

    ghost_star = _payload("akg-single.json")
    ghost_star["transformation"]["sql"] = "SELECT ghost.* FROM loan AS l"
    ghost_star["transformation"]["join_proofs"] = []
    ghost_star["transformation"]["cte_grains"] = []
    assert any(f.rule == "unclosed_column" and "ghost" in f.message for f in check_document(ghost_star))

    using_ok = _payload("akg-single.json")
    using_ok["transformation"]["sql"] = (
        "SELECT account_id FROM account JOIN loan USING (account_id)"
    )
    using_ok["transformation"]["join_proofs"] = [
        {"cte": "final", "left": "account", "right": "loan", "proof": "direct_edge", "edge_id": "D1-D9"}
    ]
    using_ok["transformation"]["cte_grains"] = []
    assert [f for f in check_document(using_ok) if f.severity == "error"] == []

    # 9. Lexical CTE scope, first-branch UNION projection, explicit CTE column list, and LATERAL join.
    cross_stmt_cte = _payload("akg-single.json")
    cross_stmt_cte["transformation"]["sql"] = (
        "WITH c AS (SELECT loan_id FROM loan) SELECT loan_id FROM c; SELECT loan_id FROM c"
    )
    cross_stmt_cte["transformation"]["join_proofs"] = []
    cross_stmt_cte["transformation"]["cte_grains"] = []
    assert any(f.rule == "unclosed_table" for f in check_document(cross_stmt_cte))

    union_second_alias = _payload("akg-single.json")
    union_second_alias["transformation"]["sql"] = (
        "WITH c AS (SELECT loan_id AS x FROM loan UNION ALL SELECT loan_id AS y FROM loan) "
        "SELECT c.y FROM c"
    )
    union_second_alias["transformation"]["join_proofs"] = []
    union_second_alias["transformation"]["cte_grains"] = []
    assert any(f.rule == "unclosed_column" for f in check_document(union_second_alias))

    explicit_cte_cols = _payload("akg-single.json")
    explicit_cte_cols["transformation"]["sql"] = (
        "WITH c(renamed_id) AS (SELECT loan_id FROM loan) SELECT c.renamed_id FROM c"
    )
    explicit_cte_cols["transformation"]["join_proofs"] = []
    explicit_cte_cols["transformation"]["cte_grains"] = []
    assert [f for f in check_document(explicit_cte_cols) if f.severity == "error"] == []

    lateral_join = _payload("akg-single.json")
    lateral_join["transformation"]["sql"] = (
        "SELECT a.account_id FROM account AS a CROSS JOIN LATERAL (SELECT loan_id FROM loan) AS l"
    )
    lateral_join["transformation"]["join_proofs"] = []
    lateral_join["transformation"]["cte_grains"] = []
    assert any(f.rule == "unsupported_join_source" for f in check_document(lateral_join))

    # 10. Resolver: empty snapshot_info {}, missing snapshot on lookup, missing socket CLI, and mid-loop -32008.
    doc = _payload("akg-data-gap.json")
    empty_snap = resolve_document(
        doc,
        ServiceSource(lambda m, p: {"jsonrpc": "2.0", "id": 1, "result": {}}),
    )
    assert [(f.location, f.rule) for f in empty_snap] == [("$.graph.snapshot", "snapshot_unavailable")]

    missing_lookup_snap = resolve_document(
        doc,
        ServiceSource(
            lambda m, p: (
                {"jsonrpc": "2.0", "id": 1, "result": {"api_version": "1", "version": "v1"}}
                if m == "graph.snapshot_info"
                else {"jsonrpc": "2.0", "id": 1, "result": {"identity_id": "x", "name": "x", "description": "", "synonyms": []}}
            )
        ),
    )
    assert any(f.rule == "snapshot_changed" for f in missing_lookup_snap)

    draft = tmp_path / "akg.json"
    draft.write_text((LENDING / "akg-data-gap.json").read_text(encoding="utf-8"), encoding="utf-8")
    rc = main(["finalize", str(draft), "--socket", str(tmp_path / "missing.sock")])
    out = capsys.readouterr().out
    assert rc == 1
    assert "$.graph.snapshot [snapshot_unavailable]" in out

    # Initial -32004 triggers diagnostic loop; -32008 on first individual target stops immediately (2 link calls total).
    diag_calls = 0

    def cancel_mid_diag(method: str, params: dict) -> dict:
        nonlocal diag_calls
        if method == "graph.snapshot_info":
            return {"jsonrpc": "2.0", "id": 1, "result": {"api_version": "1", "version": "v1"}}
        if method == "graph.get_entity_definitions":
            return {
                "jsonrpc": "2.0",
                "id": 1,
                "result": {
                    "snapshot": {"api_version": "1", "version": "v1"},
                    "identity_id": params["identity_id"],
                    "name": params["identity_id"],
                    "description": "",
                    "synonyms": [],
                    "detail_omitted": True,
                },
            }
        if method == "graph.get_entity_links":
            diag_calls += 1
            if diag_calls == 1:
                return {"jsonrpc": "2.0", "id": 1, "error": {"code": -32004, "message": "unknown target"}}
            return {"jsonrpc": "2.0", "id": 1, "error": {"code": -32008, "message": "Request cancelled"}}
        raise AssertionError(f"unexpected {method}")

    mid_doc = {
        "status": "draft",
        "resolution": "unresolved",
        "question": "Mid-loop cancellation test",
        "logical": {
            "entities": [{"identity_id": i, "name": i} for i in ("src", "t1", "t2", "t3")],
            "links": [
                {
                    "from_identity_id": "src",
                    "to_identity_id": t,
                    "entity_link_id": f"L{idx}",
                    "reading": "forward",
                    "relation": "relates",
                    "reversed_relation": False,
                    "multiplicity": "1:1",
                    "match_existence": "always",
                    "reverse_match_existence": "always",
                    "realizing_node_ids": [],
                }
                for idx, t in enumerate(("t1", "t2", "t3"), start=1)
            ],
        },
        "physical": {"datasets": [], "edges": []},
        "unresolved_reasons": ["Testing mid-loop cancellation."],
    }
    mid_findings = resolve_document(mid_doc, ServiceSource(cancel_mid_diag))
    assert diag_calls == 2
    assert all(f.rule == "request_cancelled" for f in mid_findings)


def test_group_review_cycle3_edge_case_hardening() -> None:
    # 1. Filtered window aggregate COUNT(*) FILTER (WHERE ...) OVER () is NOT scalar.
    filtered_win = _payload("akg-single.json")
    filtered_win["physical"]["datasets"][0]["grain"] = "unknown"
    filtered_win["transformation"]["sql"] = (
        "WITH w AS (SELECT loan_id, COUNT(*) FILTER (WHERE loan_id > 0) OVER () AS n FROM loan) "
        "SELECT a.account_id, w.n FROM account AS a CROSS JOIN w"
    )
    filtered_win["transformation"]["join_proofs"] = []
    filtered_win["transformation"]["cte_grains"] = []
    assert {"missing_join_proof", "unknown_grain_aggregation"} <= {f.rule for f in check_document(filtered_win)}

    # 2. Disjunctive ON (... OR 1 = 1) fails direct_edge; derived operand with ON 1 = 1 also fails direct_edge.
    or_join = _payload("akg-single.json")
    or_join["transformation"]["sql"] = (
        "SELECT a.account_id FROM account AS a JOIN loan AS l ON a.account_id = l.account_id OR 1 = 1"
    )
    or_join["transformation"]["join_proofs"] = [
        {"cte": "final", "left": "a", "right": "l", "proof": "direct_edge", "edge_id": "D1-D9"}
    ]
    or_join["transformation"]["cte_grains"] = []
    assert any(f.rule == "unaligned_direct_edge" for f in check_document(or_join))

    derived_on_true = _payload("akg-single.json")
    derived_on_true["transformation"]["sql"] = (
        "SELECT a.account_id FROM account AS a "
        "JOIN (SELECT account_id FROM loan) AS l ON 1 = 1"
    )
    derived_on_true["transformation"]["join_proofs"] = [
        {"cte": "final", "left": "a", "right": "l", "proof": "direct_edge", "edge_id": "D1-D9"}
    ]
    derived_on_true["transformation"]["cte_grains"] = []
    assert any(f.rule == "unaligned_direct_edge" for f in check_document(derived_on_true))

    # 3. Parenthesized joined table `(loan CROSS JOIN account) AS j` is rejected as unsupported_join_source.
    paren_join = _payload("akg-single.json")
    paren_join["transformation"]["sql"] = "SELECT COUNT(*) FROM (loan CROSS JOIN account) AS j"
    paren_join["transformation"]["join_proofs"] = []
    paren_join["transformation"]["cte_grains"] = []
    assert any(f.rule == "unsupported_join_source" for f in check_document(paren_join))

    # 4. Source-free SELECT rejects unclosed column.
    sourceless = _payload("akg-single.json")
    sourceless["transformation"]["sql"] = "SELECT missing_column"
    sourceless["transformation"]["join_proofs"] = []
    sourceless["transformation"]["cte_grains"] = []
    assert any(f.rule == "unclosed_column" and "missing_column" in f.message for f in check_document(sourceless))

    # 5. USING validates column existence on both sides.
    bad_using = _payload("akg-single.json")
    bad_using["transformation"]["sql"] = (
        "SELECT account_id FROM account JOIN loan USING (account_id, nonexistent_col)"
    )
    bad_using["transformation"]["join_proofs"] = [
        {"cte": "final", "left": "account", "right": "loan", "proof": "direct_edge", "edge_id": "D1-D9"}
    ]
    bad_using["transformation"]["cte_grains"] = []
    assert any(f.rule == "unclosed_column" and "nonexistent_col" in f.message for f in check_document(bad_using))

    # 6. Aliased CTE hides its original name as a SQL qualifier; positional CTE grain remap preserves grain.
    aliased_cte = _payload("akg-single.json")
    aliased_cte["transformation"]["sql"] = (
        "WITH c AS (SELECT loan_id FROM loan) SELECT c.loan_id FROM c AS renamed"
    )
    aliased_cte["transformation"]["join_proofs"] = []
    aliased_cte["transformation"]["cte_grains"] = []
    assert any(f.rule == "unclosed_column" and "'c'" in f.message for f in check_document(aliased_cte))

    renamed_grain = _payload("akg-single.json")
    renamed_grain["physical"]["datasets"][0]["grain"] = "unknown"
    renamed_grain["transformation"]["sql"] = (
        "WITH c(k, n) AS (SELECT account_id, COUNT(loan_id) FROM loan GROUP BY account_id) "
        "SELECT a.account_id, SUM(c.n) AS tot FROM c JOIN account AS a ON c.k = a.account_id GROUP BY a.account_id"
    )
    renamed_grain["transformation"]["join_proofs"] = [
        {"cte": "final", "left": "c", "right": "a", "proof": "direct_edge", "edge_id": "D1-D9"}
    ]
    renamed_grain["transformation"]["cte_grains"] = []
    assert [f for f in check_document(renamed_grain) if f.rule == "unknown_grain_aggregation"] == []

    # 7. Resolver rejects non-object result cleanly and preserves prior target error before mid-loop cancellation.
    doc = _payload("akg-data-gap.json")
    non_obj_findings = resolve_document(
        doc,
        ServiceSource(
            lambda m, p: (
                {"jsonrpc": "2.0", "id": 1, "result": {"api_version": "1", "version": "v1"}}
                if m == "graph.snapshot_info"
                else {"jsonrpc": "2.0", "id": 1, "result": []}
            )
        ),
    )
    assert any(f.rule == "snapshot_changed" for f in non_obj_findings)

    call_n = 0

    def not_found_then_cancel(method: str, params: dict) -> dict:
        nonlocal call_n
        if method == "graph.snapshot_info":
            return {"jsonrpc": "2.0", "id": 1, "result": {"api_version": "1", "version": "v1"}}
        if method == "graph.get_entity_definitions":
            return {
                "jsonrpc": "2.0",
                "id": 1,
                "result": {
                    "snapshot": {"api_version": "1", "version": "v1"},
                    "identity_id": params["identity_id"],
                    "name": params["identity_id"],
                    "description": "",
                    "synonyms": [],
                    "detail_omitted": True,
                },
            }
        if method == "graph.get_entity_links":
            call_n += 1
            if call_n in (1, 2):
                return {"jsonrpc": "2.0", "id": 1, "error": {"code": -32004, "message": "not found"}}
            return {"jsonrpc": "2.0", "id": 1, "error": {"code": -32008, "message": "Request cancelled"}}
        raise AssertionError(f"unexpected {method}")

    preserve_doc = {
        "status": "draft",
        "resolution": "unresolved",
        "question": "Preserve error before cancel",
        "logical": {
            "entities": [{"identity_id": i, "name": i} for i in ("src", "t1", "t2", "t3")],
            "links": [
                {
                    "from_identity_id": "src",
                    "to_identity_id": t,
                    "entity_link_id": f"L{idx}",
                    "reading": "forward",
                    "relation": "relates",
                    "reversed_relation": False,
                    "multiplicity": "1:1",
                    "match_existence": "always",
                    "reverse_match_existence": "always",
                    "realizing_node_ids": [],
                }
                for idx, t in enumerate(("t1", "t2", "t3"), start=1)
            ],
        },
        "physical": {"datasets": [], "edges": []},
        "unresolved_reasons": ["Testing preservation."],
    }
    pres = resolve_document(preserve_doc, ServiceSource(not_found_then_cancel))
    assert call_n == 3
    by_loc = {f.location: f.rule for f in pres}
    assert by_loc["$.logical.links['L1':forward]"] == "unknown_element"
    assert by_loc["$.logical.links['L2':forward]"] == "request_cancelled"
    assert by_loc["$.logical.links['L3':forward]"] == "request_cancelled"
