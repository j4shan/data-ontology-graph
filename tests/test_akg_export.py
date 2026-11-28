import json
from pathlib import Path

import pytest

from data_ontology_graph.akg.cli import main
from data_ontology_graph.akg.export import export_markdown
from testkit import FIXTURES


LENDING = FIXTURES / "lending"
NAMES = ["akg-single", "akg-disjoint", "akg-data-gap"]


def _payload(name: str) -> dict:
    return json.loads((LENDING / f"{name}.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("name", NAMES)
def test_export_matches_golden(name: str) -> None:
    assert export_markdown(_payload(name)) == (LENDING / f"{name}.md").read_text(encoding="utf-8")


def test_export_orients_each_directed_edge_from_its_start_endpoint() -> None:
    payload = _payload("akg-single")
    edge = payload["physical"]["edges"][0]
    payload["physical"]["edges"][0] = {
        **edge,
        "from_node_id": edge["to_node_id"],
        "from_definition_id": edge["to_definition_id"],
        "from_columns": edge["to_columns"],
        "to_node_id": edge["from_node_id"],
        "to_definition_id": edge["from_definition_id"],
        "to_columns": edge["from_columns"],
        "multiplicity": edge["reverse_multiplicity"],
        "match_existence": edge["reverse_match_existence"],
        "reverse_multiplicity": edge["multiplicity"],
        "reverse_match_existence": edge["match_existence"],
    }
    text = export_markdown(payload)
    assert "### account.account_id → loan.account_id" in text
    assert "- Each account row matches any number of loan rows; some match none." in text


def test_export_disambiguates_colliding_aliases() -> None:
    payload = _payload("akg-data-gap")
    payload["physical"]["datasets"].append({
        "node_id": "sqlite:archive.region",
        "qualified_name": "archive.main.region",
        "accessor": {"kind": "sqlite", "endpoint": "/srv/archive.sqlite"},
    })
    text = export_markdown(payload)
    assert "| lending.main.region |" in text and "| archive.main.region |" in text


def test_cli_export_refuses_a_document_with_errors(tmp_path: Path, capsys) -> None:
    broken = tmp_path / "akg.json"
    broken.write_text(json.dumps({"status": "draft"}), encoding="utf-8")
    assert main(["export", str(broken)]) == 1
    assert main(["export", str(LENDING / "akg-single.json")]) == 0
    assert capsys.readouterr().out.endswith((LENDING / "akg-single.md").read_text(encoding="utf-8"))
