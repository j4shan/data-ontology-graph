import json
from testkit import ROOT, SCHEMAS

SKILL = ROOT / "skills" / "query-graph-api"


def test_skill_is_script_free() -> None:
    scripts_dir = SKILL / "scripts"
    assert not scripts_dir.exists() or list(scripts_dir.glob("*.py")) == []


def test_the_skill_names_no_project_code() -> None:
    for path in SKILL.rglob("*"):
        if path.is_file() and path.suffix in {".md", ".py", ".yaml"}:
            text = path.read_text(encoding="utf-8")
            assert "data_ontology_graph" not in text and "../.." not in text, path


def test_skill_bundles_the_current_akg_schema() -> None:
    bundled = json.loads((SKILL / "references" / "akg.schema.json").read_text(encoding="utf-8"))
    source = json.loads((SCHEMAS / "akg.schema.json").read_text(encoding="utf-8"))
    assert bundled == source
