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
    assert "- Each account row matches any number of loan rows; a row may have no match." in text


def test_export_renders_condition_labels_pivots_and_no_value_description_fallback() -> None:
    payload = _payload("akg-single")
    payload["logical"]["links"][0]["condition"] = "the loan is active"
    payload["logical"]["links"][0]["from_label"] = "active loan"
    payload["logical"]["links"][0]["to_label"] = "repayment account"
    payload["physical"]["pivots"][0]["usage"] = {"note": "All rows in loan are active."}
    payload["physical"]["datasets"][0]["columns"][0]["value_description"] = "legacy ignored"
    text = export_markdown(payload)
    assert "When: the loan is active" in text
    assert "[from: active loan, to: repayment account]" in text
    assert "### Stated pivots" in text
    assert "All rows in loan are active." in text
    assert "legacy ignored" not in text

    # Pipes and newlines in descriptions/notes are escaped so Markdown tables stay well-formed.
    payload["physical"]["datasets"][0]["columns"][0]["description"] = "A | B"
    payload["physical"]["datasets"][0]["columns"][0]["note"] = "line 1\nline 2"
    escaped = export_markdown(payload)
    assert "| loan.loan_id | A \\| B | line 1 line 2 |" in escaped


def test_export_disambiguates_colliding_aliases() -> None:
    payload = _payload("akg-data-gap")
    payload["physical"]["datasets"].append({
        "node_id": "sqlite:archive.region",
        "qualified_name": "archive.main.region",
        "accessor": {"kind": "sqlite", "endpoint": "/srv/archive.sqlite"},
        "grain": "unknown",
    })
    text = export_markdown(payload)
    assert "| lending.main.region | `sqlite:lending.region` |" in text
    assert "| archive.main.region | `sqlite:archive.region` |" in text

    # Identical qualified_name across two accessors disambiguates by node_id.
    same_qname = _payload("akg-data-gap")
    same_qname["physical"]["datasets"].append({
        "node_id": "postgres:replica.region",
        "qualified_name": "lending.main.region",
        "accessor": {"kind": "postgres", "endpoint": "pg://replica"},
        "grain": "unknown",
    })
    same_text = export_markdown(same_qname)
    assert "| sqlite:lending.region | `sqlite:lending.region` |" in same_text
    assert "| postgres:replica.region | `postgres:replica.region` |" in same_text


def test_cli_export_refuses_a_document_with_errors(tmp_path: Path, capsys) -> None:
    broken = tmp_path / "akg.json"
    broken.write_text(json.dumps({"status": "draft"}), encoding="utf-8")
    assert main(["export", str(broken)]) == 1
    assert main(["export", str(LENDING / "akg-single.json")]) == 0
    assert capsys.readouterr().out.endswith((LENDING / "akg-single.md").read_text(encoding="utf-8"))
