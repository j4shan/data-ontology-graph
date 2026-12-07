import copy
import json
from pathlib import Path

import pytest
import yaml

from data_ontology_graph.akg import akg_json_schema, check_document, load_payload
from data_ontology_graph.akg.cli import main
from data_ontology_graph.akg.resolve import ServiceSource, YamlSource, dispatcher_call, resolve_document
from data_ontology_graph.rpc.protocol import JsonRpcDispatcher
from testkit import FIXTURES, SCHEMAS, STATED, service_of


SCHEMA = SCHEMAS / "akg.schema.json"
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


def test_source_controlled_schema_matches_model() -> None:
    assert json.loads(SCHEMA.read_text(encoding="utf-8")) == akg_json_schema()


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


LOAN_EDGE = "D1-D8"
LOAN_EDGE_AT = f"$.physical.edges['D8',{LOAN_EDGE!r}]"


def test_duplicate_edge_entity_link_and_dataset_are_reported() -> None:
    payload = _payload("akg-single.json")
    payload["physical"]["edges"].append(copy.deepcopy(payload["physical"]["edges"][0]))
    payload["physical"]["datasets"].append(copy.deepcopy(payload["physical"]["datasets"][0]))
    payload["logical"]["entities"].append(copy.deepcopy(payload["logical"]["entities"][0]))
    payload["logical"]["links"].append(copy.deepcopy(payload["logical"]["links"][0]))
    rules = {finding.rule for finding in check_document(payload)}
    assert {"duplicate_edge", "duplicate_dataset", "duplicate_entity", "duplicate_link"} <= rules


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
    for dataset in payload["physical"]["datasets"]:
        dataset.pop("entity_definitions", None)
    payload["physical"]["edges"][0]["from_definition_id"] = "D1"
    payload["physical"]["edges"][0]["to_definition_id"] = "D8"
    assert check_document(payload, final=True) == []
    findings = resolve_document(payload, _source("service", lending_service))
    locations = [(finding.location, finding.rule) for finding in findings]
    assert ("$.physical.edges['D1','D1-D8'].from_definition_id", "graph_mismatch") in locations


def test_logical_layer_mismatches_and_stated_links_resolve(lending_service) -> None:
    payload = _payload("akg-single.json")
    payload["logical"]["entities"][0]["name"] = "Wrong Name"
    payload["logical"]["links"][0]["multiplicities"] = ["1:1"]
    findings = resolve_document(payload, _source("service", lending_service))
    assert [(finding.location, finding.rule) for finding in findings] == [
        ("$.logical.entities['loan_identity'].name", "graph_mismatch"),
        ("$.logical.links['loan_identity'->'account_identity'].multiplicities", "graph_mismatch"),
    ]


def test_stated_cross_entity_link_resolves_and_hiding_stated_is_caught() -> None:
    stated_service = service_of(STATED)
    links = stated_service.get_entity_links(
        __import__("data_ontology_graph.service.contracts", fromlist=["EntityLinksRequest"]).EntityLinksRequest(
            identity_id="click_identity", link_kinds="stated"
        )
    ).model_dump(mode="json")["links"]
    impression = next(item for item in links if item["identity_id"] == "impression_identity")
    payload = {
        "status": "draft",
        "resolution": "unresolved",
        "question": "How do clicks relate to served impressions?",
        "logical": {
            "entities": [
                {"identity_id": "click_identity", "name": "Click"},
                {"identity_id": "impression_identity", "name": "Impression"},
            ],
            "links": [
                {
                    "from_identity_id": "click_identity",
                    "to_identity_id": "impression_identity",
                    "multiplicities": impression["multiplicities"],
                    "match_existences": impression["match_existences"],
                    "common_dataset_count": impression["common_dataset_count"],
                    "stated": impression["stated"],
                    "realizing_node_ids": [],
                }
            ],
        },
        "physical": {"datasets": [], "edges": []},
        "unresolved_reasons": ["Stated click-to-impression link has no realizing dataset in the catalog."],
    }
    source = ServiceSource(dispatcher_call(JsonRpcDispatcher(stated_service)))
    assert check_document(payload, final=True) == []
    assert resolve_document(payload, source) == []
    # Explicitly writing `"stated": null` when the graph holds a stated relationship is flagged.
    payload["logical"]["links"][0]["stated"] = None
    assert [(f.location, f.rule) for f in resolve_document(payload, source)] == [
        ("$.logical.links['click_identity'->'impression_identity'].stated", "graph_mismatch")
    ]


@pytest.mark.parametrize("edge_id", ["D10-D2", "D1-D8\n", "D1-D" + "9" * 5000, " D1-D8"])
def test_a_malformed_edge_id_is_an_edge_key_finding(edge_id: str) -> None:
    payload = _payload("akg-single.json")
    payload["physical"]["edges"][0]["edge_id"] = edge_id
    assert "edge_key" in [finding.rule for finding in check_document(payload)]


def test_unknown_dataset_column_and_changed_field_are_reported(lending_service) -> None:
    payload = _payload("akg-data-gap.json")
    payload["physical"]["datasets"].append({
        "node_id": "sqlite:lending.branch", "qualified_name": "lending.main.branch",
        "accessor": {"kind": "sqlite", "endpoint": "/srv/fixtures/lending.sqlite"},
    })
    loan = payload["physical"]["datasets"][0]
    loan["columns"].append({"name": "principal"})
    first = loan["columns"][0]["name"]
    loan["columns"][0]["description"] = "changed"
    loan["descriptor"]["description"] = "changed"
    loan["entity_definitions"][0]["entity_universe"] = "complete"
    locations = [(finding.location, finding.rule) for finding in resolve_document(payload, _source("service", lending_service))]
    assert locations == [
        ("$.physical.datasets['sqlite:lending.loan'].descriptor.description", "graph_mismatch"),
        (f"$.physical.datasets['sqlite:lending.loan'].columns[{first!r}].description", "graph_mismatch"),
        ("$.physical.datasets['sqlite:lending.loan'].columns['principal']", "unknown_element"),
        ("$.physical.datasets['sqlite:lending.loan'].entity_definitions['loan_identity', ['loan_id']]"
         ".entity_universe", "graph_mismatch"),
        ("$.physical.datasets['sqlite:lending.branch']", "unknown_element"),
    ]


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
        {"cte": "final", "left": "l", "right": "a", "proof": "direct_edge", "edge_id": "D1-D8"},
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

    # Unresolved document forbids transformation
    bad_unres = copy.deepcopy(_payload("akg-data-gap.json"))
    bad_unres["transformation"] = payload["transformation"]
    assert "forbidden_transformation" in {f.rule for f in check_document(bad_unres)}


def test_finalize_defaults_to_the_service_home_socket(
    lending_socket: Path, tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("DOG_SOCKET", str(lending_socket))
    draft = tmp_path / "akg.json"
    draft.write_text((LENDING / "akg-single.json").read_text(encoding="utf-8"), encoding="utf-8")
    assert main(["finalize", str(draft)]) == 0
    assert json.loads(draft.read_text(encoding="utf-8"))["status"] == "final"
