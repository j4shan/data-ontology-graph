"""Check a three-layer AKG v2 document and report findings by location, rule, and severity.

No check refuses to load a parseable document. Errors block ``finalize``; warnings mark draft
states that ``finalize`` treats as errors; info notes keys the contract does not name.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import sqlglot
import yaml
from pydantic import BaseModel, ValidationError
from sqlglot import exp
from sqlglot.errors import ParseError as SqlParseError
from yaml import YAMLError

from data_ontology_graph.akg.model import (
    AkgDocument,
    Dataset,
    DatasetGrain,
    DirectedEdge,
    LogicalEntity,
    LogicalLink,
)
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


def link_location(entity_link_id: str, reading: str) -> str:
    return f"$.logical.links[{entity_link_id!r}:{reading}]"


def dataset_location(node_id: str) -> str:
    return f"$.physical.datasets[{node_id!r}]"


def pivot_location(
    entity_link_id: str,
    reading: str,
    node_id: str,
    from_definition_id: str | None = None,
    to_definition_id: str | None = None,
) -> str:
    if from_definition_id and to_definition_id:
        return (
            f"$.physical.pivots[{entity_link_id!r}:{reading},{node_id!r},"
            f"{from_definition_id!r},{to_definition_id!r}]"
        )
    return f"$.physical.pivots[{entity_link_id!r}:{reading},{node_id!r}]"


def edge_location(from_definition_id: str | None, edge_id: str) -> str:
    if from_definition_id:
        return f"$.physical.edges[{from_definition_id!r},{edge_id!r}]"
    return f"$.physical.edges[{edge_id!r}]"


def _dataset_grain_columns(dataset: Dataset) -> set[str]:
    if isinstance(dataset.grain, DatasetGrain):
        return set(dataset.grain.columns)
    return set()


def _column_ordinal_map(dataset: Dataset) -> dict[str, int]:
    ordinals: dict[str, int] = {}
    for col in dataset.columns or []:
        if col.id is not None:
            ordinal = ids.ordinal_of(ids.COLUMN, col.id)
            if ordinal is not None:
                ordinals[col.name] = ordinal
    return ordinals


def _check_column_set_values(
    columns: list[str],
    location: str,
    label: str,
    *,
    col_ordinals: dict[str, int] | None = None,
) -> list[AkgFinding]:
    findings: list[AkgFinding] = []
    if any(not col or not col.strip() for col in columns):
        findings.append(_error(location, "invalid_column_set", f"{label} must not contain empty column names"))
    if len(columns) != len(set(columns)):
        findings.append(_error(location, "invalid_column_set", f"{label} must not contain duplicate column names"))
    if col_ordinals and all(col in col_ordinals for col in columns):
        ordered = [col_ordinals[col] for col in columns]
        if ordered != sorted(ordered):
            findings.append(
                _error(
                    location,
                    "column_position_order",
                    f"{label} must be listed in ascending column-position order",
                )
            )
    return findings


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
    dataset_col_ordinals: dict[str, dict[str, int]] = {}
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
        ordinals = _column_ordinal_map(dataset)
        dataset_col_ordinals[dataset.node_id] = ordinals
        if isinstance(dataset.grain, DatasetGrain):
            findings.extend(
                _check_column_set_values(
                    dataset.grain.columns,
                    f"{dataset_location(dataset.node_id)}.grain.columns",
                    "grain.columns",
                    col_ordinals=ordinals,
                )
            )
        for def_idx, defn in enumerate(dataset.entity_definitions or []):
            findings.extend(
                _check_column_set_values(
                    defn.dataset_columns,
                    f"{dataset_location(dataset.node_id)}.entity_definitions[{def_idx}].dataset_columns",
                    "entity_definitions.dataset_columns",
                    col_ordinals=ordinals,
                )
            )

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
        if node_id not in datasets:
            return
        ds = datasets[node_id]
        listed = {item.name for item in ds.columns or []} | _dataset_grain_columns(ds)
        if column not in listed:
            findings.append(
                AkgFinding(
                    location=location,
                    rule="unlisted_column",
                    severity=dangling,
                    message=f"column {column!r} is not listed in dataset {node_id!r}",
                )
            )

    # Layer 1: logical.links
    links_by_key: dict[tuple[str, str], LogicalLink] = {}
    links_by_id: dict[str, list[LogicalLink]] = {}
    for link in document.logical.links:
        link_key = (link.entity_link_id, link.reading)
        where = link_location(*link_key)
        if ids.ordinal_of(ids.ENTITY_LINK, link.entity_link_id) is None:
            findings.append(
                _error(
                    f"{where}.entity_link_id",
                    "entity_link_id",
                    f"{link.entity_link_id!r} is not a canonical entity link ID `L<n>`",
                )
            )
        if link_key in links_by_key:
            findings.append(
                _error(
                    where,
                    "duplicate_link",
                    f"logical link {link.entity_link_id!r} ({link.reading}) appears more than once",
                )
            )
        else:
            links_by_key[link_key] = link
            links_by_id.setdefault(link.entity_link_id, []).append(link)

        if not link.relation.strip():
            findings.append(_error(f"{where}.relation", "blank_relation", "`relation` must not be blank"))
        if link.condition is not None and not link.condition.strip():
            findings.append(_error(f"{where}.condition", "blank_condition", "`condition`, when supplied, must not be blank"))

        is_self = link.from_identity_id == link.to_identity_id
        if is_self:
            from_norm = " ".join(link.from_label.split()) if link.from_label is not None else ""
            to_norm = " ".join(link.to_label.split()) if link.to_label is not None else ""
            if not from_norm or not to_norm or from_norm == to_norm:
                findings.append(
                    _error(
                        where,
                        "self_link_labels",
                        "self-pair logical links require distinct non-blank `from_label` and `to_label`",
                    )
                )
        else:
            if link.from_label is not None and not link.from_label.strip():
                findings.append(_error(f"{where}.from_label", "blank_label", "`from_label`, when supplied, must not be blank"))
            if link.to_label is not None and not link.to_label.strip():
                findings.append(_error(f"{where}.to_label", "blank_label", "`to_label`, when supplied, must not be blank"))

        has_from = require_entity(link.from_identity_id, f"{where}.from_identity_id")
        has_to = require_entity(link.to_identity_id, f"{where}.to_identity_id")

        for index, node_id in enumerate(link.realizing_node_ids):
            ref_loc = f"{where}.realizing_node_ids[{index}]"
            if require_dataset(node_id, ref_loc) and has_from and has_to:
                dataset = datasets[node_id]
                if dataset.entity_definitions is not None:
                    defs = dataset.entity_definitions
                    if is_self:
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
                        missing = [eid for eid in (link.from_identity_id, link.to_identity_id) if eid not in present]
                        if missing:
                            findings.append(
                                AkgFinding(
                                    location=ref_loc,
                                    rule="unaligned_realization",
                                    severity=dangling,
                                    message=f"dataset {node_id!r} entity_definitions do not include {missing!r}",
                                )
                            )

    # Cross-check dual readings (forward + reverse) of the same entity_link_id for mutual consistency.
    for link_id, readings in links_by_id.items():
        if len(readings) == 2:
            first, second = readings
            where = link_location(second.entity_link_id, second.reading)
            if (
                first.from_identity_id != second.to_identity_id
                or first.to_identity_id != second.from_identity_id
                or first.relation != second.relation
                or first.condition != second.condition
                or first.from_label != second.to_label
                or first.to_label != second.from_label
                or first.reversed_relation == second.reversed_relation
                or second.multiplicity != first.multiplicity.mirrored()
                or second.match_existence != first.reverse_match_existence
                or second.reverse_match_existence != first.match_existence
            ):
                findings.append(
                    _error(
                        where,
                        "inconsistent_link_readings",
                        f"opposite readings of {link_id!r} must have swapped endpoints, swapped labels, "
                        "opposite `reversed_relation`, mirrored `multiplicity`, swapped `match_existence`, "
                        "and matching `relation`/`condition`",
                    )
                )

    # Layer 2: physical.pivots (optional stated pivot realizations)
    seen_pivots: set[tuple[str, str, str, str, str]] = set()
    pivot_referenced_cols: set[tuple[str, str]] = set()
    pivot_notes_by_link: dict[tuple[str, str], list[str]] = {}

    for pivot in document.physical.pivots:
        link_key = (pivot.entity_link_id, pivot.reading)
        where = pivot_location(
            pivot.entity_link_id,
            pivot.reading,
            pivot.node_id,
            pivot.from_definition.id,
            pivot.to_definition.id,
        )

        if ids.ordinal_of(ids.ENTITY_LINK, pivot.entity_link_id) is None:
            findings.append(
                _error(
                    f"{where}.entity_link_id",
                    "entity_link_id",
                    f"{pivot.entity_link_id!r} is not a canonical entity link ID `L<n>`",
                )
            )
        if ids.ordinal_of(ids.DEFINITION, pivot.from_definition.id) is None:
            findings.append(
                _error(
                    f"{where}.from_definition.id",
                    "definition_id",
                    f"{pivot.from_definition.id!r} is not a canonical definition ID `D<n>`",
                )
            )
        if ids.ordinal_of(ids.DEFINITION, pivot.to_definition.id) is None:
            findings.append(
                _error(
                    f"{where}.to_definition.id",
                    "definition_id",
                    f"{pivot.to_definition.id!r} is not a canonical definition ID `D<n>`",
                )
            )

        col_ords = dataset_col_ordinals.get(pivot.node_id)
        findings.extend(
            _check_column_set_values(
                pivot.from_definition.dataset_columns,
                f"{where}.from_definition.dataset_columns",
                "from_definition.dataset_columns",
                col_ordinals=col_ords,
            )
        )
        findings.extend(
            _check_column_set_values(
                pivot.to_definition.dataset_columns,
                f"{where}.to_definition.dataset_columns",
                "to_definition.dataset_columns",
                col_ordinals=col_ords,
            )
        )

        pivot_key = (
            pivot.entity_link_id,
            pivot.reading,
            pivot.node_id,
            pivot.from_definition.id,
            pivot.to_definition.id,
        )
        if pivot_key in seen_pivots:
            findings.append(
                _error(
                    where,
                    "duplicate_pivot",
                    f"stated pivot for {pivot.entity_link_id!r} ({pivot.reading}) on {pivot.node_id!r} "
                    f"({pivot.from_definition.id} -> {pivot.to_definition.id}) appears more than once",
                )
            )
        seen_pivots.add(pivot_key)

        cited_link = links_by_key.get(link_key)
        if cited_link is None:
            findings.append(
                AkgFinding(
                    location=where,
                    rule="dangling_reference",
                    severity=dangling,
                    message=(
                        f"names logical link {pivot.entity_link_id!r} ({pivot.reading}), "
                        "which is not in `logical.links`"
                    ),
                )
            )
        else:
            if pivot.node_id not in cited_link.realizing_node_ids:
                findings.append(
                    _error(
                        f"{where}.node_id",
                        "unaligned_pivot",
                        f"pivot dataset {pivot.node_id!r} is not listed in "
                        f"`logical.links[{pivot.entity_link_id!r}:{pivot.reading}].realizing_node_ids`",
                    )
                )
            if (
                cited_link.from_identity_id == cited_link.to_identity_id
                and pivot.from_definition.id == pivot.to_definition.id
            ):
                findings.append(
                    _error(
                        where,
                        "self_pivot_same_definition",
                        "self-pair pivot must reference two distinct entity definitions",
                    )
                )

        has_ds = require_dataset(pivot.node_id, f"{where}.node_id")
        if has_ds:
            ds = datasets[pivot.node_id]
            for side_name, side_ref in (
                ("from_definition", pivot.from_definition),
                ("to_definition", pivot.to_definition),
            ):
                for col in side_ref.dataset_columns:
                    pivot_referenced_cols.add((pivot.node_id, col))
                    if ds.columns is not None:
                        require_column(
                            pivot.node_id,
                            col,
                            f"{where}.{side_name}.dataset_columns[{col!r}]",
                        )
            if ds.entity_definitions is None:
                findings.append(
                    AkgFinding(
                        location=f"{where}.node_id",
                        rule="dangling_reference",
                        severity=dangling,
                        message=(
                            f"dataset {pivot.node_id!r} must list `entity_definitions` to verify "
                            f"cited pivot definitions ({pivot.from_definition.id}, {pivot.to_definition.id})"
                        ),
                    )
                )
            else:
                defs_by_id: dict[str, list[Any]] = {}
                for defn in ds.entity_definitions:
                    if defn.id is not None:
                        defs_by_id.setdefault(defn.id, []).append(defn)
                expected_entities = (
                    (cited_link.from_identity_id, cited_link.to_identity_id)
                    if cited_link is not None
                    else (None, None)
                )
                resolved_defs: list[Any] = []
                for side_name, side_ref, expected_entity in (
                    ("from_definition", pivot.from_definition, expected_entities[0]),
                    ("to_definition", pivot.to_definition, expected_entities[1]),
                ):
                    matches = defs_by_id.get(side_ref.id, [])
                    if len(matches) != 1:
                        findings.append(
                            AkgFinding(
                                location=f"{where}.{side_name}.id",
                                rule="dangling_reference",
                                severity=dangling,
                                message=(
                                    f"definition {side_ref.id!r} must resolve to exactly one entry in "
                                    f"dataset {pivot.node_id!r}.entity_definitions"
                                ),
                            )
                        )
                    else:
                        matched_def = matches[0]
                        resolved_defs.append(matched_def)
                        if expected_entity is not None and matched_def.identity_id != expected_entity:
                            findings.append(
                                _error(
                                    f"{where}.{side_name}.id",
                                    "unaligned_pivot",
                                    f"definition {side_ref.id!r} realizes {matched_def.identity_id!r}, "
                                    f"expected {expected_entity!r}",
                                )
                            )
                        if matched_def.dataset_columns != side_ref.dataset_columns:
                            findings.append(
                                _error(
                                    f"{where}.{side_name}.dataset_columns",
                                    "unaligned_pivot",
                                    f"pivot columns {side_ref.dataset_columns!r} do not match "
                                    f"definition {side_ref.id!r} columns {matched_def.dataset_columns!r}",
                                )
                            )
                if (
                    cited_link is not None
                    and cited_link.from_identity_id == cited_link.to_identity_id
                    and len(resolved_defs) == 2
                    and resolved_defs[0] is resolved_defs[1]
                ):
                    findings.append(
                        _error(
                            where,
                            "self_pivot_same_definition",
                            "self-pair pivot must resolve to two distinct entity definitions",
                        )
                    )

        if pivot.usage is not None and pivot.usage.note and pivot.usage.note.strip():
            pivot_notes_by_link.setdefault(link_key, []).append(pivot.usage.note.strip())

    # Layer 2: physical.edges
    seen_edges: set[tuple[str | None, str]] = set()
    edges_by_id: dict[str, list[DirectedEdge]] = {}
    edge_referenced_cols: set[tuple[str, str]] = set()

    for edge in document.physical.edges:
        edge_key = (edge.from_definition_id, edge.edge_id)
        where = edge_location(*edge_key)
        if edge_key in seen_edges:
            findings.append(
                _error(where, "duplicate_edge", "this directed edge already appears in `physical.edges`")
            )
        seen_edges.add(edge_key)
        edges_by_id.setdefault(edge.edge_id, []).append(edge)
        require_entity(edge.identity_id, f"{where}.identity_id")
        has_from_ds = require_dataset(edge.from_node_id, f"{where}.from_node_id")
        has_to_ds = require_dataset(edge.to_node_id, f"{where}.to_node_id")

        # Validate D<i>-D<j> key structure when snapshot-local definition IDs are present.
        ordinals = ids.edge_ordinals(edge.edge_id)
        valid_from_key = True
        valid_to_key = True
        if edge.from_definition_id is not None:
            from_ord = ids.ordinal_of(ids.DEFINITION, edge.from_definition_id)
            valid_from_key = ordinals is not None and from_ord is not None and from_ord in ordinals
            if not valid_from_key:
                findings.append(
                    _error(
                        where,
                        "edge_key",
                        f"edge_id {edge.edge_id!r} is not a canonical `D<i>-D<j>` naming {edge.from_definition_id!r}",
                    )
                )
        if edge.to_definition_id is not None:
            to_ord = ids.ordinal_of(ids.DEFINITION, edge.to_definition_id)
            if to_ord is None:
                valid_to_key = False
                findings.append(
                    _error(
                        f"{where}.to_definition_id",
                        "edge_key",
                        f"to_definition_id {edge.to_definition_id!r} is not a canonical definition ID `D<n>`",
                    )
                )
            elif ordinals is not None:
                from_ord = (
                    ids.ordinal_of(ids.DEFINITION, edge.from_definition_id)
                    if edge.from_definition_id is not None
                    else None
                )
                if to_ord not in ordinals or (from_ord is not None and to_ord == from_ord):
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
            findings.extend(
                _check_column_set_values(
                    edge.from_columns,
                    f"{where}.from_columns",
                    "from_columns",
                    col_ordinals=dataset_col_ordinals.get(edge.from_node_id),
                )
            )
            for col in edge.from_columns:
                edge_referenced_cols.add((edge.from_node_id, col))
                if ds.columns is not None:
                    require_column(edge.from_node_id, col, f"{where}.from_columns[{col!r}]")
            if edge.from_definition_id is not None and valid_from_key and ds.entity_definitions is not None:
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
            findings.extend(
                _check_column_set_values(
                    edge.to_columns,
                    f"{where}.to_columns",
                    "to_columns",
                    col_ordinals=dataset_col_ordinals.get(edge.to_node_id),
                )
            )
            for col in edge.to_columns:
                edge_referenced_cols.add((edge.to_node_id, col))
                if ds.columns is not None:
                    require_column(edge.to_node_id, col, f"{where}.to_columns[{col!r}]")
            if (
                valid_to_key
                and ds.entity_definitions is not None
                and edge.to_definition_id is not None
            ):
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

    # Top-level gaps
    for key, gap in (document.gaps or {}).items():
        location = f"$.gaps[{key!r}]"
        for index, identity_id in enumerate(gap.logical_entities or []):
            require_entity(identity_id, f"{location}.logical_entities[{index}]")
        for index, link_ref in enumerate(gap.logical_links or []):
            ref_loc = f"{location}.logical_links[{index}]"
            require_entity(link_ref.from_identity_id, f"{ref_loc}.from_identity_id")
            require_entity(link_ref.to_identity_id, f"{ref_loc}.to_identity_id")
            has_id_field = "entity_link_id" in link_ref.model_fields_set
            has_reading_field = "reading" in link_ref.model_fields_set
            if (
                (link_ref.entity_link_id is None) != (link_ref.reading is None)
                or (has_id_field and link_ref.entity_link_id is None)
                or (has_reading_field and link_ref.reading is None)
            ):
                findings.append(
                    _error(
                        ref_loc,
                        "incomplete_gap_link_citation",
                        "`entity_link_id` and `reading` must both be non-null when citing a link on `gaps[*].logical_links`",
                    )
                )
            elif link_ref.entity_link_id is not None and link_ref.reading is not None:
                if ids.ordinal_of(ids.ENTITY_LINK, link_ref.entity_link_id) is None:
                    findings.append(
                        _error(
                            f"{ref_loc}.entity_link_id",
                            "entity_link_id",
                            f"{link_ref.entity_link_id!r} is not a canonical entity link ID `L<n>`",
                        )
                    )
                else:
                    cited = links_by_key.get((link_ref.entity_link_id, link_ref.reading))
                    if cited is not None and (
                        cited.from_identity_id != link_ref.from_identity_id
                        or cited.to_identity_id != link_ref.to_identity_id
                    ):
                        findings.append(
                            _error(
                                ref_loc,
                                "gap_link_endpoint_mismatch",
                                f"gap link {link_ref.entity_link_id!r} ({link_ref.reading}) endpoints "
                                f"({link_ref.from_identity_id!r} -> {link_ref.to_identity_id!r}) disagree with "
                                f"`logical.links` ({cited.from_identity_id!r} -> {cited.to_identity_id!r})",
                            )
                        )
        for index, node_id in enumerate(gap.datasets or []):
            require_dataset(node_id, f"{location}.datasets[{index}]")
        for index, col_ref in enumerate(gap.columns or []):
            item_loc = f"{location}.columns[{index}]"
            if require_dataset(col_ref.node_id, item_loc):
                require_column(col_ref.node_id, col_ref.column, item_loc)
        for index, reference in enumerate(gap.edges or []):
            matched = (
                (reference.from_definition_id, reference.edge_id) in seen_edges
                if reference.from_definition_id is not None
                else reference.edge_id in edges_by_id
            )
            if not matched:
                findings.append(
                    AkgFinding(
                        location=f"{location}.edges[{index}]",
                        rule="dangling_reference",
                        severity=dangling,
                        message=f"names directed edge {reference.edge_id!r}, which is not in `physical.edges`",
                    )
                )

    # Layer 3 resolution contract & SQL closure verification.
    if document.resolution == "unresolved":
        if document.transformation is not None:
            findings.append(
                _error(
                    "$.transformation",
                    "forbidden_transformation",
                    "`transformation` must be omitted when `resolution` is 'unresolved'",
                )
            )
        reasons = [r for r in (document.unresolved_reasons or []) if isinstance(r, str) and r.strip()]
        if not reasons:
            findings.append(
                _error(
                    "$.unresolved_reasons",
                    "missing_unresolved_reasons",
                    "`unresolved_reasons` must provide at least one nonempty explanation when `resolution` is 'unresolved'",
                )
            )
    else:
        if document.unresolved_reasons:
            findings.append(
                _error(
                    "$.unresolved_reasons",
                    "unexpected_unresolved_reasons",
                    "`unresolved_reasons` must be omitted when `resolution` is 'resolved'",
                )
            )

        # Decision 3A: every conditional link cited by a resolved AKG must document condition handling.
        for link in document.logical.links:
            if link.condition is not None and link.condition.strip():
                link_key = (link.entity_link_id, link.reading)
                has_link_note = bool(link.usage and link.usage.note and link.usage.note.strip())
                has_pivot_note = bool(pivot_notes_by_link.get(link_key))
                if not has_link_note and not has_pivot_note:
                    findings.append(
                        AkgFinding(
                            location=link_location(*link_key),
                            rule="undocumented_condition",
                            severity=dangling,
                            message=(
                                f"conditional link {link.entity_link_id!r} ({link.reading}, condition "
                                f"{link.condition!r}) on a `resolved` AKG must document condition handling "
                                "in `logical.links[].usage.note` or a matching `physical.pivots[].usage.note`"
                            ),
                        )
                    )

        if document.transformation is None:
            findings.append(
                _error(
                    "$.transformation",
                    "missing_transformation",
                    "`transformation` is required when `resolution` is 'resolved'",
                )
            )
        else:
            findings.extend(
                _check_transformation(
                    document,
                    entities=entities,
                    datasets=datasets,
                    edges_by_id=edges_by_id,
                    referenced_layer2_cols=edge_referenced_cols | pivot_referenced_cols,
                    dangling=dangling,
                )
            )

    return findings


def _build_table_lookup(datasets: dict[str, Dataset]) -> dict[str, list[Dataset]]:
    lookup: dict[str, list[Dataset]] = {}

    def register(key: str, ds: Dataset) -> None:
        k = key.strip().lower()
        if not k:
            return
        bucket = lookup.setdefault(k, [])
        if ds not in bucket:
            bucket.append(ds)

    for ds in datasets.values():
        register(ds.node_id, ds)
        register(ds.qualified_name, ds)
        parts = ds.qualified_name.split(".")
        if parts:
            register(parts[-1], ds)
        if len(parts) >= 2:
            register(".".join(parts[-2:]), ds)
        props = ds.accessor.properties or {}
        obj = props.get("object")
        if isinstance(obj, str):
            register(obj, ds)
    return lookup


def _resolve_sql_table(table: exp.Table, lookup: dict[str, list[Dataset]]) -> Dataset | None:
    """Resolve a SQL table strictly honoring any explicit catalog/schema qualifier."""
    if table.catalog and table.db and table.name:
        matches = lookup.get(f"{table.catalog}.{table.db}.{table.name}".lower())
        return matches[0] if matches and len(matches) == 1 else None
    if table.db and table.name:
        matches = lookup.get(f"{table.db}.{table.name}".lower())
        return matches[0] if matches and len(matches) == 1 else None
    if table.name:
        matches = lookup.get(table.name.lower())
        return matches[0] if matches and len(matches) == 1 else None
    return None


def _select_cte_name(select: exp.Select) -> str:
    parent_cte = select.find_ancestor(exp.CTE)
    if parent_cte is not None and parent_cte.alias:
        return parent_cte.alias.lower()
    return "final"


@dataclass
class _SourceMeta:
    """Resolved dataset lineage, projection, and grain metadata for a CTE or derived subquery."""

    all_datasets: list[Dataset]
    projected_cols: set[str] | None
    is_scalar: bool
    established_keys: set[str] | None


@dataclass
class _BoundSource:
    """One FROM or JOIN operand bound inside a SELECT scope."""

    alias: str
    names: frozenset[str]
    dataset: Dataset | None
    cte_id: int | None
    cte_name: str | None
    subquery_id: int | None
    meta: _SourceMeta


@dataclass
class _SqlJoin:
    """One required (non-scalar-CROSS) SQL JOIN in a SELECT scope."""

    owner_cte: str
    select_id: int
    prior_sources: tuple[_BoundSource, ...]
    right_source: _BoundSource
    on_aliases: frozenset[str]
    eq_cols_by_alias: dict[str, set[str]]
    unqualified_eq_cols: frozenset[str]
    eq_pairs: tuple[tuple[str, str, str, str], ...] = ()


_WRITE_EXPRESSION_TYPES = tuple(
    cls
    for name in ("Insert", "Update", "Delete", "Create", "Drop", "Merge", "Command", "Alter")
    if (cls := getattr(exp, name, None)) is not None
)


def _dedup_datasets(items: list[Dataset]) -> list[Dataset]:
    seen: set[str] = set()
    out: list[Dataset] = []
    for ds in items:
        if ds.node_id not in seen:
            seen.add(ds.node_id)
            out.append(ds)
    return out


def _top_level_select_branches(query_expr: exp.Expression) -> list[exp.Select]:
    """Return top-level SELECT branches of a query or set operation in left-to-right order."""
    if isinstance(query_expr, exp.Subquery) and query_expr.this is not None:
        return _top_level_select_branches(query_expr.this)
    if isinstance(query_expr, exp.Select):
        return [query_expr]
    if isinstance(query_expr, (exp.Union, exp.Intersect, exp.Except)):
        left = _top_level_select_branches(query_expr.this) if query_expr.this is not None else []
        right = (
            _top_level_select_branches(query_expr.expression)
            if query_expr.expression is not None
            else []
        )
        return left + right
    return []


def _visible_ctes_for(node: exp.Expression) -> dict[str, exp.CTE]:
    """Resolve lexically visible CTEs for ``node`` within its enclosing statement only."""
    visible: dict[str, exp.CTE] = {}
    # Walk from innermost to outermost; inner WITH clauses shadow outer ones.
    current: exp.Expression | None = node
    seen_with_ids: set[int] = set()
    while current is not None:
        parent = current.parent
        # If we are inside a CTE body, only earlier sibling CTEs (or self if RECURSIVE) are visible from its WITH.
        if isinstance(current, exp.CTE) and isinstance(parent, exp.With):
            with_node = parent
            if id(with_node) not in seen_with_ids:
                seen_with_ids.add(id(with_node))
                is_recursive = bool(with_node.args.get("recursive"))
                for sibling in with_node.expressions:
                    if sibling is current:
                        if is_recursive and sibling.alias:
                            visible.setdefault(sibling.alias.lower(), sibling)
                        break
                    if sibling.alias:
                        visible.setdefault(sibling.alias.lower(), sibling)
        # If a Query owns a WITH clause and we are in its main body (not inside the WITH itself), all its CTEs are visible.
        if isinstance(current, exp.Query):
            with_node = current.args.get("with_")
            if isinstance(with_node, exp.With) and id(with_node) not in seen_with_ids:
                seen_with_ids.add(id(with_node))
                for sibling in with_node.expressions:
                    if sibling.alias:
                        visible.setdefault(sibling.alias.lower(), sibling)
        current = parent
    return visible


def _is_windowed_agg(agg: exp.AggFunc, select: exp.Select) -> bool:
    """True when ``agg`` is the function operand of a window expression in ``select`` (including FILTER/modifiers)."""
    win = agg.find_ancestor(exp.Window)
    if win is None or win.find_ancestor(exp.Select) is not select:
        return False
    # Walk upward from agg to win; if we hit win.this without crossing another AggFunc, agg is windowed.
    node: exp.Expression | None = agg
    while node is not None and node is not win:
        if node is win.this:
            return True
        if node is not agg and isinstance(node, exp.AggFunc):
            return False
        node = node.parent
    return False


def _dataset_col_names_lower(ds: Dataset) -> set[str]:
    return {c.name.lower() for c in ds.columns or []} | {
        g.lower() for g in _dataset_grain_columns(ds)
    }


def _dataset_exact_col_name(ds: Dataset, col_lower: str) -> str | None:
    for c in ds.columns or []:
        if c.name.lower() == col_lower:
            return c.name
    for g in _dataset_grain_columns(ds):
        if g.lower() == col_lower:
            return g
    return None


def _source_available_columns(src: _BoundSource) -> set[str] | None:
    """Return available lowercase column names on a bound source, or None only if unresolved."""
    if src.dataset is not None:
        return _dataset_col_names_lower(src.dataset)
    if src.meta.projected_cols is not None:
        return {c.lower() for c in src.meta.projected_cols}
    if src.meta.all_datasets:
        cols: set[str] = set()
        for ds in src.meta.all_datasets:
            cols.update(_dataset_col_names_lower(ds))
        return cols
    return None


def _extract_select_projection_and_grain(
    select: exp.Select,
    bound_sources: list[_BoundSource],
    *,
    in_set_op: bool,
) -> tuple[set[str] | None, set[str], int | None, bool, set[str] | None]:
    """Return ``(projected_cols_or_none, projection_aliases_lower, arity_or_none, is_scalar, established_keys_lower)``."""
    projected: set[str] = set()
    has_unexpanded_star = False
    all_exprs_named = True
    projection_aliases: set[str] = set()
    ordered_expr_names: list[str | None] = []
    expr_sql_to_output: dict[str, str] = {}

    for expr in select.expressions:
        if isinstance(expr, exp.Star):
            # Unqualified `*`: expand from bound_sources in this SELECT only.
            ordered_expr_names.append(None)
            all_exprs_named = False
            if bound_sources:
                expanded_any = False
                for src in bound_sources:
                    avail = _source_available_columns(src)
                    if avail is None:
                        has_unexpanded_star = True
                        break
                    projected.update(avail)
                    expanded_any = True
                if not expanded_any:
                    has_unexpanded_star = True
            else:
                has_unexpanded_star = True
            continue
        if isinstance(expr, exp.Column) and isinstance(expr.this, exp.Star):
            # Qualified wildcard `q.*`: expand ONLY from matching bound source `q`.
            ordered_expr_names.append(None)
            all_exprs_named = False
            q_parts = [p.lower() for p in (expr.catalog, expr.db, expr.table) if p]
            q_key = ".".join(q_parts)
            matched = [src for src in bound_sources if q_key in src.names]
            if matched:
                for src in matched:
                    avail = _source_available_columns(src)
                    if avail is None:
                        has_unexpanded_star = True
                        break
                    projected.update(avail)
            else:
                has_unexpanded_star = True
            continue
        if isinstance(expr, exp.Alias) and expr.alias:
            projected.add(expr.alias)
            projection_aliases.add(expr.alias.lower())
            ordered_expr_names.append(expr.alias.lower())
            if expr.this is not None:
                expr_sql_to_output[expr.this.sql().lower()] = expr.alias.lower()
                if isinstance(expr.this, exp.Column) and expr.this.name:
                    expr_sql_to_output[expr.this.name.lower()] = expr.alias.lower()
        elif isinstance(expr, exp.Column) and expr.name:
            projected.add(expr.name)
            ordered_expr_names.append(expr.name.lower())
            expr_sql_to_output[expr.sql().lower()] = expr.name.lower()
            expr_sql_to_output[expr.name.lower()] = expr.name.lower()
        else:
            ordered_expr_names.append(None)
            all_exprs_named = False

    projected_cols = None if has_unexpanded_star else projected
    arity = None if any(
        isinstance(e, exp.Star) or (isinstance(e, exp.Column) and isinstance(e.this, exp.Star))
        for e in select.expressions
    ) else len(select.expressions)

    has_non_window_agg = any(
        agg.find_ancestor(exp.Select) is select and not _is_windowed_agg(agg, select)
        for agg in select.find_all(exp.AggFunc)
    )
    group_clause = select.args.get("group")
    has_group = group_clause is not None and bool(group_clause.expressions)
    has_distinct = bool(select.args.get("distinct"))
    from_clause = select.args.get("from_") or select.args.get("from")
    has_from = from_clause is not None and from_clause.this is not None
    has_joins = bool(select.args.get("joins"))
    is_literal_scalar = (not has_from) and (not has_joins) and (not has_group)
    is_scalar = (not in_set_op) and ((has_non_window_agg and not has_group) or is_literal_scalar)

    established_keys: set[str] | None = None
    if has_group:
        keys: set[str] = set()
        all_mapped = True
        for gexpr in group_clause.expressions:
            g_sql = gexpr.sql().lower()
            if g_sql in expr_sql_to_output:
                keys.add(expr_sql_to_output[g_sql])
            elif isinstance(gexpr, exp.Column) and gexpr.name:
                mapped = expr_sql_to_output.get(gexpr.name.lower(), gexpr.name.lower())
                keys.add(mapped)
            elif isinstance(gexpr, exp.Literal) and gexpr.is_int:
                pos = int(gexpr.this) - 1
                if 0 <= pos < len(ordered_expr_names) and ordered_expr_names[pos]:
                    keys.add(ordered_expr_names[pos])  # type: ignore[arg-type]
                else:
                    all_mapped = False
            else:
                all_mapped = False
        if all_mapped and keys:
            established_keys = keys
    elif has_distinct and all_exprs_named and projected_cols:
        established_keys = {c.lower() for c in projected_cols}

    return projected_cols, projection_aliases, arity, is_scalar, established_keys


def _mandatory_conjuncts(expr: exp.Expression | None) -> list[exp.Expression]:
    """Return top-level conjunctive predicates, unwrapping parentheses and AND without entering OR/NOT."""
    if expr is None:
        return []
    if isinstance(expr, exp.Paren):
        return _mandatory_conjuncts(expr.this)
    if isinstance(expr, exp.And):
        return _mandatory_conjuncts(expr.this) + _mandatory_conjuncts(expr.expression)
    return [expr]


def _extract_join_on_columns(
    join: exp.Join,
) -> tuple[frozenset[str], dict[str, set[str]], frozenset[str], tuple[tuple[str, str, str, str], ...]]:
    """Extract mandatory cross-operand join equality pairs (from conjunctive ON `a.x = b.y` and USING) and ON aliases."""
    on_aliases: set[str] = set()
    eq_cols_by_alias: dict[str, set[str]] = {}
    unqualified_eq_cols: set[str] = set()
    eq_pairs: list[tuple[str, str, str, str]] = []

    def _col_qual(col: exp.Column) -> str:
        parts = [p.lower() for p in (col.catalog, col.db, col.table) if p]
        return ".".join(parts)

    on_expr = join.args.get("on")
    if on_expr is not None:
        for col in on_expr.find_all(exp.Column):
            if not col.name or col.name == "*":
                continue
            q = _col_qual(col)
            if q:
                on_aliases.add(q)
        for conj in _mandatory_conjuncts(on_expr):
            if isinstance(conj, exp.EQ) and isinstance(conj.this, exp.Column) and isinstance(conj.expression, exp.Column):
                lcol, rcol = conj.this, conj.expression
                if not lcol.name or not rcol.name or lcol.name == "*" or rcol.name == "*":
                    continue
                lq = _col_qual(lcol)
                rq = _col_qual(rcol)
                if lq and rq and lq == rq:
                    continue
                lc = lcol.name.lower()
                rc = rcol.name.lower()
                eq_pairs.append((lq, lc, rq, rc))
                if lq:
                    eq_cols_by_alias.setdefault(lq, set()).add(lc)
                else:
                    unqualified_eq_cols.add(lc)
                if rq:
                    eq_cols_by_alias.setdefault(rq, set()).add(rc)
                else:
                    unqualified_eq_cols.add(rc)

    for using_item in join.args.get("using") or []:
        if isinstance(using_item, (exp.Identifier, exp.Column)) and using_item.name:
            unqualified_eq_cols.add(using_item.name.lower())

    return frozenset(on_aliases), eq_cols_by_alias, frozenset(unqualified_eq_cols), tuple(eq_pairs)


def _source_join_cols(src: _BoundSource, sql_join: _SqlJoin) -> set[str]:
    cols: set[str] = set(sql_join.unqualified_eq_cols)
    for name in src.names:
        if name in sql_join.eq_cols_by_alias:
            cols.update(sql_join.eq_cols_by_alias[name])
    return cols


def _source_grain_established_for_join(src: _BoundSource, join_cols: set[str]) -> bool:
    if src.meta.is_scalar:
        return True
    if src.meta.established_keys and join_cols and src.meta.established_keys <= join_cols:
        return True
    return False


def _check_transformation(
    document: AkgDocument,
    *,
    entities: dict[str, LogicalEntity],
    datasets: dict[str, Dataset],
    edges_by_id: dict[str, list[DirectedEdge]],
    referenced_layer2_cols: set[tuple[str, str]],
    dangling: Severity,
) -> list[AkgFinding]:
    findings: list[AkgFinding] = []
    tr = document.transformation
    assert tr is not None

    try:
        parsed_stmts = [stmt for stmt in sqlglot.parse(tr.sql) if stmt is not None]
    except SqlParseError as exc:
        findings.append(_error("$.transformation.sql", "sql_parse_error", str(exc).splitlines()[0]))
        return findings

    if not parsed_stmts:
        findings.append(_error("$.transformation.sql", "sql_parse_error", "no SQL statement found"))
        return findings

    for stmt in parsed_stmts:
        if not isinstance(stmt, exp.Query):
            findings.append(
                _error(
                    "$.transformation.sql",
                    "unsupported_sql_statement",
                    f"transformation SQL must contain read-only query statements only, found {type(stmt).__name__}",
                )
            )
            return findings
        if _WRITE_EXPRESSION_TYPES and any(True for _ in stmt.find_all(_WRITE_EXPRESSION_TYPES)):
            findings.append(
                _error(
                    "$.transformation.sql",
                    "unsupported_sql_statement",
                    "transformation SQL must not contain write or DDL statements (including inside CTEs)",
                )
            )
            return findings
        for sel in stmt.find_all(exp.Select):
            if sel.args.get("into") is not None:
                findings.append(
                    _error(
                        "$.transformation.sql",
                        "unsupported_sql_statement",
                        "transformation SQL must not use `SELECT ... INTO`",
                    )
                )
                return findings
        for cte in stmt.find_all(exp.CTE):
            if cte.this is not None and not isinstance(cte.this, exp.Query):
                findings.append(
                    _error(
                        "$.transformation.sql",
                        "unsupported_sql_statement",
                        f"CTE `{cte.alias}` body must be a read-only query, found {type(cte.this).__name__}",
                    )
                )
                return findings

    table_lookup = _build_table_lookup(datasets)
    sql_referenced_cols: set[tuple[str, str]] = set()
    joined_base_datasets: set[str] = set()
    cte_visible_sources: dict[str, set[str]] = {}
    cte_bound_by_name: dict[str, dict[str, _BoundSource]] = {}
    sql_joins_by_cte: dict[str, list[_SqlJoin]] = {}
    has_additive_agg = False
    sql_params: set[str] = set()
    valid_cte_names: set[str] = {"final"}
    cte_nodes_by_name: dict[str, list[exp.CTE]] = {}

    for stmt in parsed_stmts:
        for cte in stmt.find_all(exp.CTE):
            if cte.alias:
                lname = cte.alias.lower()
                valid_cte_names.add(lname)
                cte_nodes_by_name.setdefault(lname, []).append(cte)
        for placeholder in stmt.find_all(exp.Placeholder):
            name = (placeholder.name or "").lstrip(":").strip()
            if name:
                sql_params.add(name)
        for param in stmt.find_all(exp.Parameter):
            name = (param.name or "").lstrip(":").strip()
            if name:
                sql_params.add(name)
        if any(True for _ in stmt.find_all((exp.Sum, exp.Avg, exp.Count))):
            has_additive_agg = True

    # Unified memoized resolver for CTEs, derived subqueries, and SELECTs (resolves nested CTE<->subquery chains cleanly).
    query_meta_cache: dict[int, _SourceMeta] = {}
    select_bound_cache: dict[int, list[tuple[_BoundSource, exp.Join | None]]] = {}
    select_info_cache: dict[int, dict[str, Any]] = {}
    reported_unclosed_tables: set[int] = set()
    reported_arity_queries: set[int] = set()

    def _bind_item(
        item: exp.Expression,
        visible_ctes: dict[str, exp.CTE],
        visiting: set[int],
    ) -> _BoundSource | None:
        if isinstance(item, exp.Table):
            raw_name = item.name.lower() if item.name else ""
            alias = (item.alias or item.name or "").lower()
            if raw_name in visible_ctes and not item.db and not item.catalog:
                cte_node = visible_ctes[raw_name]
                meta = _resolve_cte(cte_node, visiting)
                names = frozenset(n for n in (alias, raw_name) if n)
                return _BoundSource(
                    alias=alias,
                    names=names,
                    dataset=None,
                    cte_id=id(cte_node),
                    cte_name=raw_name,
                    subquery_id=None,
                    meta=meta,
                )
            ds = _resolve_sql_table(item, table_lookup)
            if ds is None:
                if id(item) not in reported_unclosed_tables:
                    reported_unclosed_tables.add(id(item))
                    findings.append(
                        _error(
                            "$.transformation.sql",
                            "unclosed_table",
                            f"SQL references table {item.sql()!r}, which is not uniquely resolved in `physical.datasets`",
                        )
                    )
                return None
            parts = ds.qualified_name.split(".")
            short_name = parts[-1].lower()
            two_part = ".".join(parts[-2:]).lower() if len(parts) >= 2 else ""
            name_set = {ds.qualified_name.lower(), short_name, ds.node_id.lower()}
            if two_part:
                name_set.add(two_part)
            if alias:
                name_set.add(alias)
            if item.alias:
                # When aliased, column qualifiers should match the alias; keep table names for join_proof matching.
                qual_names = frozenset({alias})
            else:
                qual_names = frozenset(n for n in name_set if n)
            meta = _SourceMeta(all_datasets=[ds], projected_cols=None, is_scalar=False, established_keys=None)
            return _BoundSource(
                alias=alias,
                names=frozenset(n for n in name_set if n) if not item.alias else frozenset({alias, ds.qualified_name.lower(), short_name, ds.node_id.lower()} | ({two_part} if two_part else set())),
                dataset=ds,
                cte_id=None,
                cte_name=None,
                subquery_id=None,
                meta=meta,
            )
        if isinstance(item, exp.Subquery):
            if item.this is None or not isinstance(item.this, exp.Query):
                return None
            alias = (item.alias or "").lower()
            meta = _resolve_query(item.this, visiting)
            names = frozenset({alias}) if alias else frozenset()
            return _BoundSource(
                alias=alias,
                names=names,
                dataset=None,
                cte_id=None,
                cte_name=None,
                subquery_id=id(item),
                meta=meta,
            )
        return None

    def _resolve_select(select: exp.Select, visiting: set[int], *, in_set_op: bool = False) -> _SourceMeta:
        sid = id(select)
        if sid in query_meta_cache:
            return query_meta_cache[sid]
        if sid in visiting:
            return _SourceMeta([], None, False, None)
        visiting.add(sid)

        visible_ctes = _visible_ctes_for(select)
        from_and_join_items: list[tuple[exp.Expression, exp.Join | None]] = []
        from_clause = select.args.get("from_") or select.args.get("from")
        if from_clause is not None and from_clause.this is not None:
            from_and_join_items.append((from_clause.this, None))
        for join in list(select.args.get("joins") or []):
            if join.this is not None:
                from_and_join_items.append((join.this, join))

        bound_items: list[tuple[_BoundSource, exp.Join | None]] = []
        all_ds: list[Dataset] = []
        for item, join in from_and_join_items:
            bound = _bind_item(item, visible_ctes, visiting)
            if bound is not None:
                bound_items.append((bound, join))
                all_ds.extend(bound.meta.all_datasets)

        bound_sources = [b for b, _ in bound_items]
        projected_cols, projection_aliases, arity, is_scalar, established_keys = (
            _extract_select_projection_and_grain(select, bound_sources, in_set_op=in_set_op)
        )
        meta = _SourceMeta(
            all_datasets=_dedup_datasets(all_ds),
            projected_cols=projected_cols,
            is_scalar=is_scalar,
            established_keys=established_keys,
        )
        visiting.discard(sid)
        query_meta_cache[sid] = meta
        select_bound_cache[sid] = bound_items
        select_info_cache[sid] = {
            "select": select,
            "owner_cte": _select_cte_name(select),
            "from_and_join_items": from_and_join_items,
            "bound_items": bound_items,
            "bound_sources": bound_sources,
            "projection_aliases": projection_aliases,
            "arity": arity,
            "meta": meta,
        }
        return meta

    def _resolve_query(query_expr: exp.Expression, visiting: set[int]) -> _SourceMeta:
        qid = id(query_expr)
        if qid in query_meta_cache:
            return query_meta_cache[qid]
        if qid in visiting:
            return _SourceMeta([], None, False, None)
        branches = _top_level_select_branches(query_expr)
        if not branches:
            return _SourceMeta([], None, False, None)
        if len(branches) == 1:
            meta = _resolve_select(branches[0], visiting, in_set_op=False)
            query_meta_cache[qid] = meta
            return meta
        visiting.add(qid)
        branch_metas = [_resolve_select(b, visiting, in_set_op=True) for b in branches]
        first_arity = select_info_cache[id(branches[0])]["arity"]
        if first_arity is not None and qid not in reported_arity_queries:
            for b_idx, b in enumerate(branches[1:], start=2):
                b_arity = select_info_cache[id(b)]["arity"]
                if b_arity is not None and b_arity != first_arity:
                    reported_arity_queries.add(qid)
                    findings.append(
                        _error(
                            "$.transformation.sql",
                            "set_operation_arity",
                            f"set operation branch #{b_idx} projects {b_arity} column(s), expected {first_arity}",
                        )
                    )
                    break
        all_ds = _dedup_datasets([ds for m in branch_metas for ds in m.all_datasets])
        # ANSI SQL set-operation output column names come positionally from the first branch.
        meta = _SourceMeta(
            all_datasets=all_ds,
            projected_cols=branch_metas[0].projected_cols,
            is_scalar=False,
            established_keys=None,
        )
        visiting.discard(qid)
        query_meta_cache[qid] = meta
        return meta

    def _resolve_cte(cte: exp.CTE, visiting: set[int]) -> _SourceMeta:
        cid = id(cte)
        if cid in query_meta_cache:
            return query_meta_cache[cid]
        if cid in visiting:
            return _SourceMeta([], None, False, None)
        visiting.add(cid)
        inner_meta = _resolve_query(cte.this, visiting) if cte.this is not None else _SourceMeta([], None, False, None)
        alias_expr = cte.args.get("alias")
        explicit_cols = [
            c.name for c in (alias_expr.args.get("columns") or []) if getattr(c, "name", None)
        ] if isinstance(alias_expr, exp.TableAlias) else []
        if explicit_cols:
            branches = _top_level_select_branches(cte.this) if cte.this is not None else []
            first_arity = select_info_cache[id(branches[0])]["arity"] if branches and id(branches[0]) in select_info_cache else None
            if first_arity is not None and len(explicit_cols) != first_arity:
                findings.append(
                    _error(
                        "$.transformation.sql",
                        "cte_column_arity",
                        f"CTE `{cte.alias}` declares {len(explicit_cols)} column alias(es), but query projects {first_arity}",
                    )
                )
            # Remap established keys positionally through explicit CTE column aliases when possible.
            remapped_keys: set[str] | None = None
            if inner_meta.established_keys is not None and branches:
                b0 = branches[0]
                pos_names: list[str | None] = []
                for expr in b0.expressions:
                    if isinstance(expr, exp.Alias) and expr.alias:
                        pos_names.append(expr.alias.lower())
                    elif isinstance(expr, exp.Column) and expr.name and not isinstance(expr.this, exp.Star):
                        pos_names.append(expr.name.lower())
                    else:
                        pos_names.append(None)
                if len(pos_names) == len(explicit_cols):
                    name_to_alias = {
                        orig: explicit_cols[i].lower()
                        for i, orig in enumerate(pos_names)
                        if orig is not None
                    }
                    if all(k in name_to_alias for k in inner_meta.established_keys):
                        remapped_keys = {name_to_alias[k] for k in inner_meta.established_keys}
            meta = _SourceMeta(
                all_datasets=inner_meta.all_datasets,
                projected_cols=set(explicit_cols),
                is_scalar=inner_meta.is_scalar,
                established_keys=remapped_keys,
            )
        else:
            meta = inner_meta
        visiting.discard(cid)
        query_meta_cache[cid] = meta
        return meta

    # Ensure every SELECT and CTE in every parsed statement is resolved into select_info_cache.
    for stmt in parsed_stmts:
        for cte in stmt.find_all(exp.CTE):
            _resolve_cte(cte, set())
        _resolve_query(stmt, set())
        for select in stmt.find_all(exp.Select):
            if id(select) not in select_info_cache:
                in_set = isinstance(select.parent, (exp.Union, exp.Intersect, exp.Except))
                _resolve_select(select, set(), in_set_op=in_set)

    # Pass 2: column closure (unified across base tables, CTEs, derived subqueries, wildcards, USING) and per-join inventory.
    def _qual_matches_source(qual: str, src: _BoundSource, item_map: dict[int, exp.Expression]) -> bool:
        raw_item = item_map.get(id(src))
        # When any table or CTE is explicitly aliased, only its alias is valid as a SQL column qualifier.
        if isinstance(raw_item, exp.Table) and raw_item.alias:
            return qual == src.alias
        if src.dataset is not None:
            return qual in src.names
        return qual == src.alias or (src.cte_name is not None and qual == src.cte_name)

    for stmt in parsed_stmts:
        for select in stmt.find_all(exp.Select):
            info = select_info_cache[id(select)]
            owner_cte: str = info["owner_cte"]
            visible = cte_visible_sources.setdefault(owner_cte, set())
            bound_map = cte_bound_by_name.setdefault(owner_cte, {})

            # Map each _BoundSource to its raw AST item to know whether a base table/CTE was explicitly aliased.
            raw_items_by_bound: dict[int, exp.Expression] = {}
            from_and_join_items: list[tuple[exp.Expression, exp.Join | None]] = info["from_and_join_items"]
            bound_items: list[tuple[_BoundSource, exp.Join | None]] = info["bound_items"]

            # Walk raw FROM and JOIN items so unsupported operands (LATERAL, parenthesized joins) are never silently skipped.
            bound_iter = iter(bound_items)
            next_bound = next(bound_iter, None)
            prior_sources: list[_BoundSource] = []
            coalesced_using_counts: dict[str, int] = {}

            for raw_item, join in from_and_join_items:
                if next_bound is not None and next_bound[1] is join:
                    bound = next_bound[0]
                    raw_items_by_bound[id(bound)] = raw_item
                    next_bound = next(bound_iter, None)
                else:
                    # Either an already-reported unclosed_table, or an unsupported operand (LATERAL, parenthesized table/join).
                    if not isinstance(raw_item, exp.Table):
                        findings.append(
                            _error(
                                "$.transformation.sql",
                                "unsupported_join_source",
                                f"SQL uses unsupported table/join source {raw_item.sql()!r}",
                            )
                        )
                    continue

                for n in bound.names:
                    visible.add(n)
                    bound_map[n] = bound

                if join is None:
                    prior_sources.append(bound)
                    continue

                # Validate every USING column against BOTH accumulated left sources and the right join operand.
                for u in join.args.get("using") or []:
                    if isinstance(u, (exp.Identifier, exp.Column)) and u.name:
                        u_low = u.name.lower()
                        in_prior = any(
                            (avail := _source_available_columns(ps)) is None or u_low in avail
                            for ps in prior_sources
                        )
                        r_avail = _source_available_columns(bound)
                        in_right = r_avail is None or u_low in r_avail
                        if not in_prior or not in_right:
                            findings.append(
                                _error(
                                    "$.transformation.sql",
                                    "unclosed_column",
                                    f"JOIN USING ({u.name}) requires column {u.name!r} to exist on both joined operands",
                                )
                            )
                        else:
                            coalesced_using_counts[u_low] = coalesced_using_counts.get(u_low, 0) + 1
                            for ps in prior_sources:
                                if ps.dataset is not None:
                                    exact = _dataset_exact_col_name(ps.dataset, u_low)
                                    if exact is not None:
                                        sql_referenced_cols.add((ps.dataset.node_id, exact))
                            if bound.dataset is not None:
                                exact = _dataset_exact_col_name(bound.dataset, u_low)
                                if exact is not None:
                                    sql_referenced_cols.add((bound.dataset.node_id, exact))

                is_cross = (join.args.get("kind") or "").upper() == "CROSS"
                scalar_exempt = is_cross and (
                    bound.meta.is_scalar
                    or (bool(prior_sources) and all(ps.meta.is_scalar for ps in prior_sources))
                )
                if not scalar_exempt:
                    on_aliases, eq_cols_by_alias, unqual_eq, eq_pairs = _extract_join_on_columns(join)
                    sql_join = _SqlJoin(
                        owner_cte=owner_cte,
                        select_id=id(select),
                        prior_sources=tuple(prior_sources),
                        right_source=bound,
                        on_aliases=on_aliases,
                        eq_cols_by_alias=eq_cols_by_alias,
                        unqualified_eq_cols=unqual_eq,
                        eq_pairs=eq_pairs,
                    )
                    sql_joins_by_cte.setdefault(owner_cte, []).append(sql_join)

                    right_jcols = _source_join_cols(bound, sql_join)
                    if not _source_grain_established_for_join(bound, right_jcols):
                        for ds in bound.meta.all_datasets:
                            joined_base_datasets.add(ds.node_id)
                    relevant_priors = [
                        ps for ps in prior_sources if not on_aliases or (ps.names & on_aliases)
                    ] or list(prior_sources)
                    for ps in relevant_priors:
                        ps_jcols = _source_join_cols(ps, sql_join)
                        if not _source_grain_established_for_join(ps, ps_jcols):
                            for ds in ps.meta.all_datasets:
                                joined_base_datasets.add(ds.node_id)

                prior_sources.append(bound)

            info["raw_items_by_bound"] = raw_items_by_bound

            # Build enclosing SELECT scope chain for correlated subqueries.
            scope_chain: list[dict[str, Any]] = [info]
            anc = select.find_ancestor(exp.Select)
            while anc is not None:
                if id(anc) in select_info_cache:
                    scope_chain.append(select_info_cache[id(anc)])
                anc = anc.find_ancestor(exp.Select)

            projection_aliases: set[str] = info["projection_aliases"]
            select_bound_sources: list[_BoundSource] = info["bound_sources"]

            for col in select.find_all(exp.Column):
                if col.find_ancestor(exp.Select) is not select:
                    continue
                is_star = isinstance(col.this, exp.Star) or col.name == "*"
                qual_parts = [p.lower() for p in (col.catalog, col.db, col.table) if p]
                qualifier = ".".join(qual_parts)

                if is_star:
                    # Validate qualified wildcard `qualifier.*` against visible scopes.
                    if qualifier:
                        found_star = False
                        for sc in scope_chain:
                            sc_map = sc.get("raw_items_by_bound", {})
                            for src in sc["bound_sources"]:
                                if _qual_matches_source(qualifier, src, sc_map):
                                    found_star = True
                                    if src.dataset is not None:
                                        for ds_col in src.dataset.columns or []:
                                            sql_referenced_cols.add((src.dataset.node_id, ds_col.name))
                                    break
                            if found_star:
                                break
                        if not found_star:
                            findings.append(
                                _error(
                                    "$.transformation.sql",
                                    "unclosed_column",
                                    f"SQL references unknown qualifier {qualifier!r} in {col.sql()!r}",
                                )
                            )
                    continue

                col_name = col.name
                if not col_name:
                    continue
                col_low = col_name.lower()

                if qualifier:
                    resolved = False
                    for sc in scope_chain:
                        sc_map = sc.get("raw_items_by_bound", {})
                        for src in sc["bound_sources"]:
                            if not _qual_matches_source(qualifier, src, sc_map):
                                continue
                            resolved = True
                            avail = _source_available_columns(src)
                            if src.dataset is not None:
                                exact = _dataset_exact_col_name(src.dataset, col_low)
                                if exact is None:
                                    findings.append(
                                        _error(
                                            "$.transformation.sql",
                                            "unclosed_column",
                                            f"SQL references column {col.sql()!r} on dataset {src.dataset.node_id!r}, "
                                            "which is not listed in Layer 2 `physical.datasets[].columns` or `grain`",
                                        )
                                    )
                                else:
                                    sql_referenced_cols.add((src.dataset.node_id, exact))
                            elif avail is not None and col_low not in avail:
                                label = f"CTE {src.cte_name!r}" if src.cte_name else f"derived table {qualifier!r}"
                                findings.append(
                                    _error(
                                        "$.transformation.sql",
                                        "unclosed_column",
                                        f"SQL references column {col.sql()!r} on {label}, which is not projected by it",
                                    )
                                )
                            break
                        if resolved:
                            break
                    if not resolved:
                        findings.append(
                            _error(
                                "$.transformation.sql",
                                "unclosed_column",
                                f"SQL references unknown qualifier {qualifier!r} in {col.sql()!r}",
                            )
                        )
                else:
                    # Allow unqualified SELECT projection aliases in ORDER BY, HAVING, or GROUP BY.
                    in_alias_clause = any(
                        (anc_clause := col.find_ancestor(cls)) is not None
                        and anc_clause.find_ancestor(exp.Select) is select
                        for cls in (exp.Order, exp.Having, exp.Group)
                    )
                    if in_alias_clause and col_low in projection_aliases:
                        continue

                    # Unified unqualified lookup across ALL bound sources (including sourceless SELECTs via outer scope_chain).
                    matched_local: list[_BoundSource] = []
                    has_unknown_source = False
                    for src in select_bound_sources:
                        avail = _source_available_columns(src)
                        if avail is None:
                            has_unknown_source = True
                        elif col_low in avail:
                            matched_local.append(src)

                    if len(matched_local) > 1 + coalesced_using_counts.get(col_low, 0):
                        findings.append(
                            _error(
                                "$.transformation.sql",
                                "ambiguous_column",
                                f"SQL references ambiguous unqualified column {col.sql()!r} present on multiple sources in scope",
                            )
                        )
                    elif len(matched_local) >= 1:
                        for src in matched_local:
                            if src.dataset is not None:
                                exact = _dataset_exact_col_name(src.dataset, col_low)
                                if exact is not None:
                                    sql_referenced_cols.add((src.dataset.node_id, exact))
                    elif not has_unknown_source:
                        # Check outer scopes for legitimate correlated subquery references.
                        found_outer = False
                        for sc in scope_chain[1:]:
                            for src in sc["bound_sources"]:
                                avail = _source_available_columns(src)
                                if avail is not None and col_low in avail:
                                    found_outer = True
                                    if src.dataset is not None:
                                        exact = _dataset_exact_col_name(src.dataset, col_low)
                                        if exact is not None:
                                            sql_referenced_cols.add((src.dataset.node_id, exact))
                                    break
                            if found_outer:
                                break
                        if not found_outer:
                            findings.append(
                                _error(
                                    "$.transformation.sql",
                                    "unclosed_column",
                                    f"SQL references unqualified column {col.sql()!r}, which is not listed in "
                                    "Layer 2 columns or projected by sources in scope",
                                )
                            )

    def _proof_matches_sql_join(
        left_key: str, right_key: str, sj: _SqlJoin
    ) -> tuple[_BoundSource, _BoundSource] | None:
        if left_key == right_key:
            return None
        right_names = sj.right_source.names
        prior_matches_left = [ps for ps in sj.prior_sources if left_key in ps.names]
        prior_matches_right = [ps for ps in sj.prior_sources if right_key in ps.names]
        if right_key in right_names and prior_matches_left:
            if sj.on_aliases and any(ps.names & sj.on_aliases for ps in sj.prior_sources):
                prior_matches_left = [ps for ps in prior_matches_left if ps.names & sj.on_aliases]
            if prior_matches_left:
                return prior_matches_left[0], sj.right_source
        if left_key in right_names and prior_matches_right:
            if sj.on_aliases and any(ps.names & sj.on_aliases for ps in sj.prior_sources):
                prior_matches_right = [ps for ps in prior_matches_right if ps.names & sj.on_aliases]
            if prior_matches_right:
                return sj.right_source, prior_matches_right[0]
        return None

    # Join proof checks (1-to-1 binding against individual _SqlJoin instances)
    used_edge_ids: set[str] = set()
    conformed_proofs: list[
        tuple[str, str, _BoundSource | None, _BoundSource | None, str, _SqlJoin | None]
    ] = []
    seen_proof_keys: set[tuple[str, str, str, str, str | None, str | None]] = set()
    covered_join_ids: set[tuple[str, int]] = set()

    for idx, proof in enumerate(tr.join_proofs):
        loc = f"$.transformation.join_proofs[{idx}]"
        cte_key = proof.cte.lower()
        left_key = proof.left.lower()
        right_key = proof.right.lower()
        proof_sig = (cte_key, left_key, right_key, proof.proof, proof.edge_id, proof.identity_id)
        # Allow identical proof signatures only when multiple uncovered joins in the same CTE (e.g. UNION branches) need them.
        uncovered_matches: list[tuple[int, _SqlJoin, _BoundSource, _BoundSource]] = []
        for j_idx, sj in enumerate(sql_joins_by_cte.get(cte_key, [])):
            if (cte_key, j_idx) in covered_join_ids:
                continue
            pair = _proof_matches_sql_join(left_key, right_key, sj)
            if pair is not None:
                uncovered_matches.append((j_idx, sj, pair[0], pair[1]))

        if proof_sig in seen_proof_keys and not uncovered_matches:
            findings.append(
                _error(
                    loc,
                    "duplicate_join_proof",
                    f"duplicate join_proof for `{proof.cte}` ({proof.left} JOIN {proof.right})",
                )
            )
            continue
        seen_proof_keys.add(proof_sig)

        if left_key == right_key:
            findings.append(
                _error(
                    loc,
                    "invalid_join_operands",
                    f"join_proof `left` and `right` operands must be distinct aliases (both {proof.left!r})",
                )
            )

        if cte_key not in valid_cte_names:
            findings.append(
                _error(
                    f"{loc}.cte",
                    "unknown_cte",
                    f"join_proof cites CTE {proof.cte!r}, which is not defined in `transformation.sql`",
                )
            )
        else:
            visible = cte_visible_sources.get(cte_key, set())
            if visible:
                for side_field, side_val in (("left", left_key), ("right", right_key)):
                    if side_val not in visible:
                        findings.append(
                            AkgFinding(
                                location=f"{loc}.{side_field}",
                                rule="unknown_join_operand",
                                severity=dangling,
                                message=(
                                    f"join_proof `{side_field}` operand {getattr(proof, side_field)!r} "
                                    f"is not a table or CTE alias in scope of `{proof.cte}`"
                                ),
                            )
                        )

        matched_join: _SqlJoin | None = None
        left_bound: _BoundSource | None = None
        right_bound: _BoundSource | None = None
        if uncovered_matches:
            j_idx, matched_join, left_bound, right_bound = uncovered_matches[0]
            covered_join_ids.add((cte_key, j_idx))
        else:
            left_bound = cte_bound_by_name.get(cte_key, {}).get(left_key)
            right_bound = cte_bound_by_name.get(cte_key, {}).get(right_key)

        left_datasets = list(left_bound.meta.all_datasets) if left_bound is not None else []
        right_datasets = list(right_bound.meta.all_datasets) if right_bound is not None else []

        if proof.proof == "direct_edge":
            if not proof.edge_id:
                findings.append(_error(f"{loc}.edge_id", "missing_edge_id", "`direct_edge` proof requires `edge_id`"))
            elif proof.edge_id not in edges_by_id:
                findings.append(
                    _error(
                        f"{loc}.edge_id",
                        "dangling_reference",
                        f"join_proof cites edge_id {proof.edge_id!r}, which is not in `physical.edges`",
                    )
                )
            else:
                used_edge_ids.add(proof.edge_id)
                if left_bound is not None and right_bound is not None:
                    left_ids = {ds.node_id for ds in left_datasets}
                    right_ids = {ds.node_id for ds in right_datasets}
                    candidate_edges = edges_by_id[proof.edge_id]
                    aligned_edges = [
                        e
                        for e in candidate_edges
                        if (e.from_node_id in left_ids and e.to_node_id in right_ids)
                        or (e.from_node_id in right_ids and e.to_node_id in left_ids)
                    ]
                    if not aligned_edges:
                        findings.append(
                            _error(
                                f"{loc}.edge_id",
                                "unaligned_direct_edge",
                                f"`direct_edge` proof cites edge {proof.edge_id!r}, which does not connect "
                                f"datasets of `{proof.left}` ({sorted(left_ids)!r}) and `{proof.right}` ({sorted(right_ids)!r})",
                            )
                        )
                    elif matched_join is not None:
                        if left_bound.dataset is not None and right_bound.dataset is not None:
                            # Verify exact pair-by-pair correspondence on mandatory conjunctive equalities / USING.
                            def _pair_equated(l_col: str, r_col: str) -> bool:
                                if l_col == r_col and l_col in matched_join.unqualified_eq_cols:
                                    return True
                                for lq, lc, rq, rc in matched_join.eq_pairs:
                                    if (
                                        (not lq or lq in left_bound.names)
                                        and (not rq or rq in right_bound.names)
                                        and lc == l_col
                                        and rc == r_col
                                    ) or (
                                        (not lq or lq in right_bound.names)
                                        and (not rq or rq in left_bound.names)
                                        and lc == r_col
                                        and rc == l_col
                                    ):
                                        return True
                                return False

                            cols_ok = False
                            for e in aligned_edges:
                                fcols = [c.lower() for c in e.from_columns]
                                tcols = [c.lower() for c in e.to_columns]
                                if (
                                    e.from_node_id == left_bound.dataset.node_id
                                    and e.to_node_id == right_bound.dataset.node_id
                                    and len(fcols) == len(tcols)
                                    and all(_pair_equated(fc, tc) for fc, tc in zip(fcols, tcols))
                                ) or (
                                    e.from_node_id == right_bound.dataset.node_id
                                    and e.to_node_id == left_bound.dataset.node_id
                                    and len(fcols) == len(tcols)
                                    and all(_pair_equated(tc, fc) for fc, tc in zip(fcols, tcols))
                                ):
                                    cols_ok = True
                                    break
                            if not cols_ok:
                                findings.append(
                                    _error(
                                        f"{loc}.edge_id",
                                        "unaligned_direct_edge",
                                        f"`direct_edge` proof cites edge {proof.edge_id!r}, whose endpoint columns "
                                        f"are not equated pairwise in mandatory join predicates between `{proof.left}` and `{proof.right}`",
                                    )
                                )
                        elif not matched_join.eq_pairs and not matched_join.unqualified_eq_cols:
                            findings.append(
                                _error(
                                    f"{loc}.edge_id",
                                    "unaligned_direct_edge",
                                    f"`direct_edge` proof cites edge {proof.edge_id!r}, but the join between "
                                    f"`{proof.left}` and `{proof.right}` has no mandatory cross-operand equality predicate",
                                )
                            )
        elif proof.proof == "conformed_identity":
            if not proof.identity_id:
                findings.append(
                    _error(f"{loc}.identity_id", "missing_identity_id", "`conformed_identity` proof requires `identity_id`")
                )
            else:
                if proof.identity_id not in entities:
                    findings.append(
                        AkgFinding(
                            location=f"{loc}.identity_id",
                            rule="dangling_reference",
                            severity=dangling,
                            message=f"join_proof cites identity_id {proof.identity_id!r}, not in `logical.entities`",
                        )
                    )
                conformed_proofs.append((loc, cte_key, left_bound, right_bound, proof.identity_id, matched_join))
                # Require explicit entity_definitions evidence on BOTH resolved operands (including non-empty lineage).
                for side_field, side_bound, side_datasets in (
                    ("left", left_bound, left_datasets),
                    ("right", right_bound, right_datasets),
                ):
                    if side_bound is None:
                        continue
                    if not side_datasets or not any(
                        any(d.identity_id == proof.identity_id for d in (ds.entity_definitions or []))
                        for ds in side_datasets
                    ):
                        ds_names = ", ".join(repr(ds.node_id) for ds in side_datasets) if side_datasets else "no Layer-2 dataset"
                        findings.append(
                            _error(
                                f"{loc}.{side_field}",
                                "unaligned_conformed_identity",
                                f"`conformed_identity` proof cites {proof.identity_id!r}, which is not defined in "
                                f"`entity_definitions` of {ds_names}",
                            )
                        )
        elif proof.proof in ("polymorphic_guard", "domain_range"):
            if not proof.columns:
                findings.append(
                    AkgFinding(
                        location=f"{loc}.columns",
                        rule="missing_proof_columns",
                        severity=dangling,
                        message=f"`{proof.proof}` proof should list the participating `columns`",
                    )
                )
            else:
                left_avail = _source_available_columns(left_bound) if left_bound is not None else None
                right_avail = _source_available_columns(right_bound) if right_bound is not None else None
                for col_idx, raw_col in enumerate(proof.columns):
                    col_text = raw_col.strip()
                    if not col_text:
                        findings.append(
                            _error(
                                f"{loc}.columns[{col_idx}]",
                                "unclosed_proof_column",
                                f"`{proof.proof}` proof column entry must not be blank",
                            )
                        )
                        continue
                    if "." in col_text:
                        q, cname = col_text.rsplit(".", 1)
                        q_low = q.strip().lower()
                        c_low = cname.strip().lower()
                        if left_bound is not None and q_low in left_bound.names:
                            if left_avail is not None and c_low not in left_avail:
                                findings.append(
                                    _error(
                                        f"{loc}.columns[{col_idx}]",
                                        "unclosed_proof_column",
                                        f"`{proof.proof}` proof cites column {raw_col!r}, not available on `{proof.left}`",
                                    )
                                )
                        elif right_bound is not None and q_low in right_bound.names:
                            if right_avail is not None and c_low not in right_avail:
                                findings.append(
                                    _error(
                                        f"{loc}.columns[{col_idx}]",
                                        "unclosed_proof_column",
                                        f"`{proof.proof}` proof cites column {raw_col!r}, not available on `{proof.right}`",
                                    )
                                )
                        else:
                            findings.append(
                                _error(
                                    f"{loc}.columns[{col_idx}]",
                                    "unclosed_proof_column",
                                    f"`{proof.proof}` proof column {raw_col!r} qualifier {q!r} does not match `{proof.left}` or `{proof.right}`",
                                )
                            )
                    else:
                        c_low = col_text.lower()
                        in_left = left_avail is not None and c_low in left_avail
                        in_right = right_avail is not None and c_low in right_avail
                        if in_left and in_right:
                            findings.append(
                                _error(
                                    f"{loc}.columns[{col_idx}]",
                                    "ambiguous_proof_column",
                                    f"`{proof.proof}` proof column {raw_col!r} appears on both `{proof.left}` and `{proof.right}`; qualify it as `alias.column`",
                                )
                            )
                        elif (left_avail is not None or right_avail is not None) and not (in_left or in_right):
                            findings.append(
                                _error(
                                    f"{loc}.columns[{col_idx}]",
                                    "unclosed_proof_column",
                                    f"`{proof.proof}` proof cites column {raw_col!r}, not listed in Layer 2 columns of `{proof.left}` or `{proof.right}`",
                                )
                            )

    for cte_name, joins_list in sql_joins_by_cte.items():
        for j_idx, sj in enumerate(joins_list):
            if (cte_name, j_idx) not in covered_join_ids:
                findings.append(
                    _error(
                        "$.transformation.join_proofs",
                        "missing_join_proof",
                        f"CTE `{cte_name}` joins `{sj.right_source.alias}` with no matching `join_proofs` entry",
                    )
                )

    # Grain & unknown safety gates
    if has_additive_agg:
        for edge_id in used_edge_ids:
            for edge in edges_by_id.get(edge_id, []):
                if edge.multiplicity == "unknown" or edge.reverse_multiplicity == "unknown":
                    findings.append(
                        _error(
                            "$.transformation.sql",
                            "unknown_multiplicity_aggregation",
                            f"additive aggregation traverses edge {edge_id!r} with `multiplicity: 'unknown'` — must resolve as `unresolved`",
                        )
                    )
        for _loc, _cte_name, left_bound, right_bound, identity_id, matched_join in conformed_proofs:
            for side_bound in (left_bound, right_bound):
                if side_bound is None:
                    continue
                if side_bound.meta.is_scalar:
                    continue
                if matched_join is not None and _source_grain_established_for_join(
                    side_bound, _source_join_cols(side_bound, matched_join)
                ):
                    continue
                for side_ds in side_bound.meta.all_datasets:
                    defs_for_id = [
                        d for d in (side_ds.entity_definitions or []) if d.identity_id == identity_id
                    ]
                    if defs_for_id and any(d.unique is None or d.unique == "unknown" for d in defs_for_id):
                        findings.append(
                            _error(
                                "$.transformation.sql",
                                "unknown_multiplicity_aggregation",
                                f"additive aggregation uses `conformed_identity` ({identity_id!r}) on dataset "
                                f"{side_ds.node_id!r} where `unique` is omitted or `'unknown'` — must resolve as `unresolved`",
                            )
                        )
        for node_id in joined_base_datasets:
            ds = datasets.get(node_id)
            if ds is not None and ds.grain == "unknown":
                findings.append(
                    _error(
                        "$.transformation.sql",
                        "unknown_grain_aggregation",
                        f"additive aggregation joins dataset {node_id!r} whose `grain` is `'unknown'` — must resolve as `unresolved`",
                    )
                )

    # Parameter binding checks
    declared_params: dict[str, int] = {}
    for idx, binding in enumerate(tr.param_bindings):
        norm = binding.param.lstrip(":").strip()
        declared_params[norm] = idx
        if binding.gap_id is not None:
            gap_obj = (document.gaps or {}).get(binding.gap_id)
            if gap_obj is None:
                findings.append(
                    AkgFinding(
                        location=f"$.transformation.param_bindings[{idx}].gap_id",
                        rule="dangling_reference",
                        severity=dangling,
                        message=f"param binding cites gap_id {binding.gap_id!r}, which is not in `gaps`",
                    )
                )
            elif gap_obj.kind != "domain_unknown":
                findings.append(
                    AkgFinding(
                        location=f"$.transformation.param_bindings[{idx}].gap_id",
                        rule="param_binding_gap_kind",
                        severity=dangling,
                        message=(
                            f"param binding cites gap {binding.gap_id!r} with kind {gap_obj.kind!r}, "
                            "expected 'domain_unknown'"
                        ),
                    )
                )
    for param_name in sorted(sql_params):
        if param_name not in declared_params:
            findings.append(
                _error(
                    "$.transformation.param_bindings",
                    "unbound_param",
                    f"SQL uses bind parameter `:{param_name}` with no matching entry in `param_bindings`",
                )
            )

    # CTE grain & output checks
    for idx, cg in enumerate(tr.cte_grains):
        cg_name = cg.cte.lower()
        if cg_name not in valid_cte_names:
            findings.append(
                _error(
                    f"$.transformation.cte_grains[{idx}].cte",
                    "unknown_cte",
                    f"cte_grains names {cg.cte!r}, which is not a CTE in `transformation.sql`",
                )
            )
        elif isinstance(cg.keys, list) and len(cg.keys) == 0 and cg_name != "final":
            nodes = cte_nodes_by_name.get(cg_name, [])
            if nodes and not any(query_meta_cache.get(id(n), _SourceMeta([], None, False, None)).is_scalar for n in nodes):
                findings.append(
                    _error(
                        f"$.transformation.cte_grains[{idx}].keys",
                        "invalid_scalar_cte_grain",
                        f"cte_grains declares scalar grain (`keys: []`) for `{cg.cte}`, but its SQL query is not a 1-row scalar total",
                    )
                )
    for idx, out in enumerate(tr.outputs):
        if out.cte.lower() not in valid_cte_names:
            findings.append(
                _error(
                    f"$.transformation.outputs[{idx}].cte",
                    "unknown_cte",
                    f"output {out.name!r} names CTE {out.cte!r}, which is not in `transformation.sql`",
                )
            )

    # Dead-column pruning warning on resolved AKGs (promoted to error by finalize)
    for ds in datasets.values():
        grain_cols = _dataset_grain_columns(ds)
        for col in ds.columns or []:
            key = (ds.node_id, col.name)
            if key not in sql_referenced_cols and key not in referenced_layer2_cols and col.name not in grain_cols:
                findings.append(
                    AkgFinding(
                        location=f"{dataset_location(ds.node_id)}.columns[{col.name!r}]",
                        rule="unused_column",
                        severity=dangling,
                        message=f"column {col.name!r} is listed in Layer 2 but not referenced in `transformation.sql`, edges, pivots, or grain",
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
