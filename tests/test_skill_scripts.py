from __future__ import annotations

import json
import re
import shlex
from pathlib import Path

from data_ontology_graph.akg.check import check_document
from data_ontology_graph.akg.resolve import YamlSource, resolve_document
from data_ontology_graph.rpc.client import normalize_method
from data_ontology_graph.rpc.protocol import JsonRpcDispatcher
from data_ontology_graph.service.read import GraphReadService
from testkit import FIXTURES, ROOT, SCHEMAS, build_snapshot_from_yaml

SKILL = ROOT / "skills" / "query-graph-api"
EXPECTED_SKILL_FILES = {
    "SKILL.md",
    "agents/openai.yaml",
    "references/akg-format.md",
    "references/akg.schema.json",
    "references/graph-api.md",
}
SCRIPT_SUFFIXES = {".py", ".sh", ".bash", ".zsh", ".js", ".ts", ".mjs", ".cjs", ".rb", ".pl"}
REMOVED_TOKENS_NEVER_IN_SKILL = (
    "next_cursor",
    "value_description",
    "entity_expression",
    "entity_metadata",
    "effective_description",
    "link_kinds",
    "exclude_restatements",
    "dataset_threshold",
    "fan_out_threshold",
    'detail: "essential"',
    "entity_relationship",
)


def _lending_dispatcher() -> JsonRpcDispatcher:
    snapshot, _ = build_snapshot_from_yaml(FIXTURES / "lending" / "catalog.yaml")
    return JsonRpcDispatcher(GraphReadService(snapshot))


def _extract_fenced_blocks(markdown: str, language: str) -> list[str]:
    pattern = re.compile(rf"```{re.escape(language)}\n(.*?)```", re.DOTALL)
    return [match.group(1) for match in pattern.finditer(markdown)]


def _extract_client_commands(markdown: str) -> list[list[str]]:
    commands: list[list[str]] = []
    for block in _extract_fenced_blocks(markdown, "bash"):
        # Join multi-line single-quoted payloads before splitting lines.
        tokens = shlex.split(block)
        idx = 0
        while idx < len(tokens):
            if tokens[idx] == "data-ontology-graph-client":
                end = idx + 1
                while end < len(tokens) and tokens[end] != "data-ontology-graph-client":
                    end += 1
                commands.append(tokens[idx + 1 : end])
                idx = end
            else:
                idx += 1
    return commands


def test_skill_is_script_free_and_declarative() -> None:
    files = {
        path.relative_to(SKILL).as_posix()
        for path in SKILL.rglob("*")
        if path.is_file()
    }
    assert files == EXPECTED_SKILL_FILES
    for path in SKILL.rglob("*"):
        if path.is_file():
            assert path.suffix.lower() not in SCRIPT_SUFFIXES, path
            assert not (path.stat().st_mode & 0o111), f"executable file in skill: {path}"


def test_the_skill_names_no_project_code_or_broken_socket_flag() -> None:
    for path in SKILL.rglob("*"):
        if path.is_file() and path.suffix in {".md", ".py", ".yaml", ".json"}:
            text = path.read_text(encoding="utf-8")
            assert "data_ontology_graph" not in text and "../.." not in text, path
            assert '--socket "$DOG_SOCKET"' not in text, path


def test_skill_bundles_the_current_akg_schema() -> None:
    bundled_raw = (SKILL / "references" / "akg.schema.json").read_text(encoding="utf-8")
    source_raw = (SCHEMAS / "akg.schema.json").read_text(encoding="utf-8")
    assert bundled_raw == source_raw
    assert json.loads(bundled_raw) == json.loads(source_raw)


def test_skill_documents_exact_served_methods_and_phase3_contract() -> None:
    dispatcher = _lending_dispatcher()
    served_methods = set(dispatcher._methods.keys())

    skill_md = (SKILL / "SKILL.md").read_text(encoding="utf-8")
    api_md = (SKILL / "references" / "graph-api.md").read_text(encoding="utf-8")
    akg_md = (SKILL / "references" / "akg-format.md").read_text(encoding="utf-8")

    # Exact ### `graph.<method>` headings in graph-api.md must match served methods.
    documented_headings = set(re.findall(r"^### `(graph\.[a-z_]+)`$", api_md, re.MULTILINE))
    assert documented_headings == served_methods

    for full_method in served_methods:
        short_name = full_method.removeprefix("graph.")
        assert short_name in skill_md, f"SKILL.md missing method {short_name}"

    # Critical Phase 2/3 contract tokens.
    assert "-32008" in skill_md and "-32008" in api_md
    assert "data-ontology-graph-akg" in skill_md
    for key in (
        "physical.pivots",
        "entity_link_id",
        "reading",
        "realizing_node_ids",
        "grain",
        "unresolved_reasons",
        "join_proofs",
        "cte_grains",
        "undocumented_condition",
        "from_definition_id",
    ):
        assert key in akg_md, f"akg-format.md missing Phase 3 key {key}"

    # Removed tokens must never appear in SKILL.md.
    for token in REMOVED_TOKENS_NEVER_IN_SKILL:
        assert token not in skill_md, f"SKILL.md contains removed token {token!r}"

    # Removed tokens in graph-api.md may only appear on explicit removal/rejection lines.
    for line in api_md.splitlines():
        for token in (
            "next_cursor",
            "value_description",
            "entity_expression",
            "entity_metadata",
            "effective_description",
        ):
            assert token not in line, f"graph-api.md contains stale token {token!r}: {line}"
        for token in (
            "link_kinds",
            "exclude_restatements",
            "dataset_threshold",
            "fan_out_threshold",
            "entity_relationship",
            'detail: "essential"',
        ):
            if token in line and "entity_relationship_count" not in line:
                assert any(
                    word in line.lower() for word in ("removed", "fail", "reject", "-32602")
                ), f"graph-api.md mentions removed token outside rejection note: {line}"

    # next_cursor never appears in akg-format.md; value_description appears only in the explicit removal note.
    assert "next_cursor" not in akg_md
    for line in akg_md.splitlines():
        if "value_description" in line:
            assert "removed" in line.lower(), f"akg-format.md uses value_description outside removal note: {line}"


def test_documented_rpc_examples_execute_cleanly_against_lending_catalog() -> None:
    dispatcher = _lending_dispatcher()
    checked_count = 0
    for md_path in (SKILL / "SKILL.md", SKILL / "references" / "graph-api.md"):
        commands = _extract_client_commands(md_path.read_text(encoding="utf-8"))
        assert commands, f"no client commands found in {md_path}"
        for args in commands:
            # Strip optional flags like --socket PATH.
            idx = 0
            while idx < len(args) and args[idx].startswith("-"):
                idx += 2 if args[idx] in {"--socket", "--params", "--stash-threshold", "--stash-dir", "--wait"} else 1
            method = args[idx]
            raw_json = args[idx + 1] if idx + 1 < len(args) else "{}"
            if method == "batch":
                items = json.loads(raw_json)
                assert isinstance(items, list) and items
                batch_req = [
                    {
                        "jsonrpc": "2.0",
                        "id": i + 1,
                        "method": normalize_method(item["method"]),
                        "params": item.get("params", {}),
                    }
                    for i, item in enumerate(items)
                ]
                replies = dispatcher.dispatch(batch_req)
                assert isinstance(replies, list) and len(replies) == len(batch_req)
                for reply in replies:
                    assert "result" in reply, f"batch example failed in {md_path}: {reply}"
                checked_count += len(replies)
            else:
                params = json.loads(raw_json)
                reply = dispatcher.dispatch_one(
                    {
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": normalize_method(method),
                        "params": params,
                    }
                )
                assert "result" in reply, f"example {method} failed in {md_path}: {reply}"
                checked_count += 1
    assert checked_count >= 15


def test_worked_akg_examples_pass_finalize_and_lending_resolution() -> None:
    akg_md = (SKILL / "references" / "akg-format.md").read_text(encoding="utf-8")
    blocks = _extract_fenced_blocks(akg_md, "json")
    assert len(blocks) == 2, f"expected 2 worked AKG JSON examples, got {len(blocks)}"
    source = YamlSource.load(FIXTURES / "lending" / "catalog.yaml")
    resolutions = set()
    for index, raw in enumerate(blocks):
        doc = json.loads(raw)
        resolutions.add(doc["resolution"])
        findings = check_document(doc, final=True)
        findings.extend(resolve_document(doc, source))
        errors_or_warnings = [f for f in findings if f.severity in {"error", "warning"}]
        assert errors_or_warnings == [], (
            f"worked AKG example #{index + 1} failed check/resolve: {errors_or_warnings}"
        )
    assert resolutions == {"resolved", "unresolved"}
