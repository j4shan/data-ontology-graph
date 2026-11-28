"""Check a two-layer AKG document and report findings by location, rule, and severity.

No check refuses to load a parseable document. Errors block ``finalize``; warnings mark draft
states that ``finalize`` treats as errors; info notes keys the contract does not name.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ValidationError
from yaml import YAMLError

from data_ontology_graph.akg.model import AkgDocument, Dataset, LogicalEntity
from data_ontology_graph.builder.intermediary import _format_location
from data_ontology_graph.model import ids


Severity = Literal["error", "warning", "info"]


class AkgFinding(BaseModel):
    location: str
    rule: str
    severity: Severity
    message: str
    line: int | None = None
    column: int | None = None


def load_payload(path: Path | str) -> tuple[Any, list[AkgFinding]]:
    """Read JSON, or YAML for a `.yaml`/`.yml` file. A parse error is one error finding."""
    source = Path(path)
    text = source.read_text(encoding="utf-8")
    try:
        if source.suffix in (".yaml", ".yml"):
            return yaml.safe_load(text), []
        return json.loads(text), []
    except json.JSONDecodeError as error:
        return None, [_error("$", "parse_error", error.msg, error.lineno, error.colno)]
    except YAMLError as error:
        mark = getattr(error, "problem_mark", None)
        return None, [
            _error(
                "$",
                "parse_error",
                str(error).splitlines()[0],
                mark.line + 1 if mark else None,
                mark.column + 1 if mark else None,
            )
        ]


def write_payload(path: Path | str, payload: Any) -> None:
    """Replace the document atomically, keeping its JSON or YAML form."""
    target = Path(path)
    if target.suffix in (".yaml", ".yml"):
        text = yaml.safe_dump(payload, sort_keys=False, allow_unicode=True)
    else:
        text = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    temporary = target.with_name(f".{target.name}.tmp")
    temporary.write_text(text, encoding="utf-8")
    os.replace(temporary, target)


def check_document(payload: Any, *, final: bool = False) -> list[AkgFinding]:
    """Return every finding for one parsed document; ``final`` applies the finalize rules."""
    try:
        document = AkgDocument.model_validate(payload)
    except ValidationError as error:
        return [
            _error(_format_location(item["loc"]), item["type"], item["msg"])
            for item in error.errors(include_url=False, include_context=False)
        ]
    findings = _references(document, "error" if final else "warning")
    findings.extend(_unknown_keys(document, "$"))
    return findings


def has_errors(findings: list[AkgFinding]) -> bool:
    return any(finding.severity == "error" for finding in findings)


def entity_location(identity_id: str) -> str:
    return f"$.logical.entities[{identity_id!r}]"


def link_location(from_identity_id: str, to_identity_id: str) -> str:
    return f"$.logical.links[{from_identity_id!r}->{to_identity_id!r}]"


def dataset_location(node_id: str) -> str:
    return f"$.physical.datasets[{node_id!r}]"


def edge_location(from_definition_id: str, edge_id: str) -> str:
    return f"$.physical.edges[{from_definition_id!r},{edge_id!r}]"


def _references(document: AkgDocument, dangling: Severity) -> list[AkgFinding]:
    findings: list[AkgFinding] = []

    entities: dict[str, LogicalEntity] = {}
    for index, entity in enumerate(document.logical.entities):
        if entity.identity_id in entities:
            findings.append(
                _error(
                    f"$.logical.entities[{index}]",
                    "duplicate_entity",
                    f"logical entity {entity.identity_id!r} appears more than once",
                )
            )
        entities.setdefault(entity.identity_id, entity)

    datasets: dict[str, Dataset] = {}
    for index, dataset in enumerate(document.physical.datasets):
        if dataset.node_id in datasets:
            findings.append(
                _error(
                    f"$.physical.datasets[{index}]",
                    "duplicate_dataset",
                    f"dataset {dataset.node_id!r} appears more than once",
                )
            )
        datasets.setdefault(dataset.node_id, dataset)

    def require_entity(identity_id: str, location: str) -> bool:
        if identity_id in entities:
            return True
        findings.append(
            AkgFinding(
                location=location,
                rule="dangling_reference",
                severity=dangling,
                message=f"names logical entity {identity_id!r}, which is not in `logical.entities`",
            )
        )
        return False

    def require_dataset(node_id: str, location: str) -> bool:
        if node_id in datasets:
            return True
        findings.append(
            AkgFinding(
                location=location,
                rule="dangling_reference",
                severity=dangling,
                message=f"names dataset {node_id!r}, which is not in `physical.datasets`",
            )
        )
        return False

    def require_column(node_id: str, column: str, location: str) -> None:
        listed = {item.name for item in datasets[node_id].columns or []} if node_id in datasets else set()
        if node_id in datasets and column not in listed:
            findings.append(
                AkgFinding(
                    location=location,
                    rule="unlisted_column",
                    severity=dangling,
                    message=f"column {column!r} is not listed in dataset {node_id!r}",
                )
            )

    seen_links: set[tuple[str, str]] = set()
    for link in document.logical.links:
        pair = (link.from_identity_id, link.to_identity_id)
        where = link_location(*pair)
        if pair in seen_links:
            findings.append(
                _error(where, "duplicate_link", f"logical link {pair[0]!r} -> {pair[1]!r} appears more than once")
            )
        seen_links.add(pair)
        has_from = require_entity(link.from_identity_id, f"{where}.from_identity_id")
        has_to = require_entity(link.to_identity_id, f"{where}.to_identity_id")
        if link.stated is not None and ids.ordinal_of(ids.ENTITY_RELATIONSHIP, link.stated.id) is None:
            findings.append(
                _error(f"{where}.stated.id", "stated_id", f"{link.stated.id!r} is not a cross-entity ID `X<n>`")
            )
        for index, node_id in enumerate(link.realizing_node_ids):
            ref_loc = f"{where}.realizing_node_ids[{index}]"
            if require_dataset(node_id, ref_loc) and has_from and has_to:
                dataset = datasets[node_id]
                if dataset.entity_definitions is not None:
                    defs = dataset.entity_definitions
                    if link.from_identity_id == link.to_identity_id:
                        matching = sum(1 for item in defs if item.identity_id == link.from_identity_id)
                        if matching < 2:
                            findings.append(
                                AkgFinding(
                                    location=ref_loc,
                                    rule="unaligned_realization",
                                    severity=dangling,
                                    message=(
                                        f"dataset {node_id!r} lists fewer than 2 definitions of "
                                        f"{link.from_identity_id!r} for self-link"
                                    ),
                                )
                            )
                    else:
                        present = {item.identity_id for item in defs}
                        missing = [eid for eid in pair if eid not in present]
                        if missing:
                            findings.append(
                                AkgFinding(
                                    location=ref_loc,
                                    rule="unaligned_realization",
                                    severity=dangling,
                                    message=f"dataset {node_id!r} entity_definitions do not include {missing!r}",
                                )
                            )

    seen_edges: set[tuple[str, str]] = set()
    for edge in document.physical.edges:
        edge_key = (edge.from_definition_id, edge.edge_id)
        where = edge_location(*edge_key)
        if edge_key in seen_edges:
            findings.append(
                _error(where, "duplicate_edge", "this directed edge already appears in `physical.edges`")
            )
        seen_edges.add(edge_key)
        require_entity(edge.identity_id, f"{where}.identity_id")
        has_from_ds = require_dataset(edge.from_node_id, f"{where}.from_node_id")
        has_to_ds = require_dataset(edge.to_node_id, f"{where}.to_node_id")

        ordinals = ids.edge_ordinals(edge.edge_id)
        from_ord = ids.ordinal_of(ids.DEFINITION, edge.from_definition_id)
        valid_from_key = ordinals is not None and from_ord is not None and from_ord in ordinals
        valid_to_key = True
        if not valid_from_key:
            findings.append(
                _error(
                    where,
                    "edge_key",
                    f"edge_id {edge.edge_id!r} is not a canonical `D<i>-D<j>` naming {edge.from_definition_id!r}",
                )
            )
        elif edge.to_definition_id is not None:
            to_ord = ids.ordinal_of(ids.DEFINITION, edge.to_definition_id)
            if to_ord is None or to_ord not in ordinals or to_ord == from_ord:
                valid_to_key = False
                findings.append(
                    _error(
                        f"{where}.to_definition_id",
                        "edge_key",
                        f"to_definition_id {edge.to_definition_id!r} does not match the other endpoint of {edge.edge_id!r}",
                    )
                )

        if has_from_ds:
            ds = datasets[edge.from_node_id]
            if ds.columns is not None:
                for col in edge.from_columns:
                    require_column(edge.from_node_id, col, f"{where}.from_columns[{col!r}]")
            if valid_from_key and ds.entity_definitions is not None:
                def_ids = {d.id for d in ds.entity_definitions if d.id is not None}
                if def_ids and edge.from_definition_id not in def_ids:
                    findings.append(
                        AkgFinding(
                            location=f"{where}.from_definition_id",
                            rule="dangling_reference",
                            severity=dangling,
                            message=(
                                f"definition {edge.from_definition_id!r} is not listed in "
                                f"dataset {edge.from_node_id!r}.entity_definitions"
                            ),
                        )
                    )
        if has_to_ds:
            ds = datasets[edge.to_node_id]
            if ds.columns is not None:
                for col in edge.to_columns:
                    require_column(edge.to_node_id, col, f"{where}.to_columns[{col!r}]")
            if valid_from_key and valid_to_key and ds.entity_definitions is not None and edge.to_definition_id is not None:
                def_ids = {d.id for d in ds.entity_definitions if d.id is not None}
                if def_ids and edge.to_definition_id not in def_ids:
                    findings.append(
                        AkgFinding(
                            location=f"{where}.to_definition_id",
                            rule="dangling_reference",
                            severity=dangling,
                            message=(
                                f"definition {edge.to_definition_id!r} is not listed in "
                                f"dataset {edge.to_node_id!r}.entity_definitions"
                            ),
                        )
                    )

    for key, comparison in (document.comparisons or {}).items():
        location = f"$.comparisons[{key!r}]"
        for index, node_id in enumerate(comparison.anchors):
            require_dataset(node_id, f"{location}.anchors[{index}]")
        for key_index, align_key in enumerate(comparison.align_on):
            key_loc = f"{location}.align_on[{key_index}]"
            if align_key.identity_id is not None:
                require_entity(align_key.identity_id, f"{key_loc}.identity_id")
            for col_index, reference in enumerate(align_key.columns):
                item_loc = f"{key_loc}.columns[{col_index}]"
                if require_dataset(reference.node_id, item_loc):
                    require_column(reference.node_id, reference.column, item_loc)

    for key, gap in (document.gaps or {}).items():
        location = f"$.gaps[{key!r}]"
        for index, identity_id in enumerate(gap.logical_entities or []):
            require_entity(identity_id, f"{location}.logical_entities[{index}]")
        for index, link_ref in enumerate(gap.logical_links or []):
            # Validate endpoints against logical.entities so missing links (absent from logical.links) are legal.
            require_entity(link_ref.from_identity_id, f"{location}.logical_links[{index}].from_identity_id")
            require_entity(link_ref.to_identity_id, f"{location}.logical_links[{index}].to_identity_id")
        for index, node_id in enumerate(gap.datasets or []):
            require_dataset(node_id, f"{location}.datasets[{index}]")
        for index, col_ref in enumerate(gap.columns or []):
            item_loc = f"{location}.columns[{index}]"
            if require_dataset(col_ref.node_id, item_loc):
                require_column(col_ref.node_id, col_ref.column, item_loc)
        for index, reference in enumerate(gap.edges or []):
            if (reference.from_definition_id, reference.edge_id) not in seen_edges:
                findings.append(
                    AkgFinding(
                        location=f"{location}.edges[{index}]",
                        rule="dangling_reference",
                        severity=dangling,
                        message=(
                            f"names directed edge {reference.edge_id!r} leaving entity definition "
                            f"{reference.from_definition_id!r}, which is not in `physical.edges`"
                        ),
                    )
                )
    return findings


def _unknown_keys(value: Any, location: str) -> list[AkgFinding]:
    findings: list[AkgFinding] = []
    if isinstance(value, BaseModel):
        for key in value.model_extra or {}:
            findings.append(
                AkgFinding(
                    location=f"{location}.{key}",
                    rule="unknown_key",
                    severity="info",
                    message="key is not part of the contract; it is kept and not checked",
                )
            )
        for name, field in type(value).model_fields.items():
            findings.extend(_unknown_keys(getattr(value, name), f"{location}.{field.alias or name}"))
    elif isinstance(value, dict):
        for key, item in value.items():
            findings.extend(_unknown_keys(item, f"{location}[{key!r}]"))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            findings.extend(_unknown_keys(item, f"{location}[{index}]"))
    return findings


def _error(
    location: str, rule: str, message: str, line: int | None = None, column: int | None = None
) -> AkgFinding:
    return AkgFinding(
        location=location, rule=rule, severity="error", message=message, line=line, column=column
    )
