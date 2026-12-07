"""Check a three-layer AKG v2 document and report findings by location, rule, and severity.

No check refuses to load a parseable document. Errors block ``finalize``; warnings mark draft
states that ``finalize`` treats as errors; info notes keys the contract does not name.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Literal

import sqlglot
import yaml
from pydantic import BaseModel, ValidationError
from sqlglot import exp
from sqlglot.errors import ParseError as SqlParseError
from yaml import YAMLError

from data_ontology_graph.akg.model import AkgDocument, Dataset, DirectedEdge, LogicalEntity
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


def edge_location(from_definition_id: str | None, edge_id: str) -> str:
    if from_definition_id:
        return f"$.physical.edges[{from_definition_id!r},{edge_id!r}]"
    return f"$.physical.edges[{edge_id!r}]"


def _dataset_grain_columns(dataset: Dataset) -> set[str]:
    if not isinstance(dataset.grain, dict):
        return set()
    cols: set[str] = set()
    for comp in dataset.grain.get("components") or []:
        if isinstance(comp, dict):
            for col in comp.get("dataset_columns") or []:
                if isinstance(col, str):
                    cols.add(col)
    return cols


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
        if (
            link.stated is not None
            and document.graph is not None
            and document.graph.snapshot is not None
            and ids.ordinal_of(ids.ENTITY_RELATIONSHIP, link.stated.id) is None
        ):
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
        valid_from_key = True
        valid_to_key = True
        if edge.from_definition_id is not None:
            ordinals = ids.edge_ordinals(edge.edge_id)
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
            for col in edge.to_columns:
                edge_referenced_cols.add((edge.to_node_id, col))
                if ds.columns is not None:
                    require_column(edge.to_node_id, col, f"{where}.to_columns[{col!r}]")
            if (
                edge.from_definition_id is not None
                and valid_from_key
                and valid_to_key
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

    for key, gap in (document.gaps or {}).items():
        location = f"$.gaps[{key!r}]"
        for index, identity_id in enumerate(gap.logical_entities or []):
            require_entity(identity_id, f"{location}.logical_entities[{index}]")
        for index, link_ref in enumerate(gap.logical_links or []):
            require_entity(link_ref.from_identity_id, f"{location}.logical_links[{index}].from_identity_id")
            require_entity(link_ref.to_identity_id, f"{location}.logical_links[{index}].to_identity_id")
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
                    edge_referenced_cols=edge_referenced_cols,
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
    candidates = []
    if table.catalog and table.db and table.name:
        candidates.append(f"{table.catalog}.{table.db}.{table.name}")
    if table.db and table.name:
        candidates.append(f"{table.db}.{table.name}")
    if table.name:
        candidates.append(table.name)
    for cand in candidates:
        matches = lookup.get(cand.lower())
        if matches and len(matches) == 1:
            return matches[0]
        if matches:
            return matches[0]
    return None


def _check_transformation(
    document: AkgDocument,
    *,
    entities: dict[str, LogicalEntity],
    datasets: dict[str, Dataset],
    edges_by_id: dict[str, list[DirectedEdge]],
    edge_referenced_cols: set[tuple[str, str]],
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

    table_lookup = _build_table_lookup(datasets)
    defined_ctes: set[str] = set()
    sql_referenced_cols: set[tuple[str, str]] = set()
    joined_base_datasets: set[str] = set()
    non_cross_join_count = 0
    has_additive_agg = False
    sql_params: set[str] = set()

    for stmt in parsed_stmts:
        for cte in stmt.find_all(exp.CTE):
            if cte.alias:
                defined_ctes.add(cte.alias.lower())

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

        # Check every SELECT scope for table & column closure and joins.
        for select in stmt.find_all(exp.Select):
            alias_to_ds: dict[str, Dataset] = {}
            local_ctes: set[str] = set()
            base_tables_in_scope: list[Dataset] = []

            from_clause = select.args.get("from_") or select.args.get("from")
            joins = list(select.args.get("joins") or [])

            table_sources: list[tuple[exp.Table, bool]] = []
            if from_clause is not None and isinstance(from_clause.this, exp.Table):
                table_sources.append((from_clause.this, False))
            for join in joins:
                is_cross = (join.args.get("kind") or "").upper() == "CROSS"
                if not is_cross:
                    non_cross_join_count += 1
                if isinstance(join.this, exp.Table):
                    table_sources.append((join.this, not is_cross))

            for tbl, is_joined in table_sources:
                raw_name = tbl.name.lower() if tbl.name else ""
                alias = (tbl.alias or tbl.name or "").lower()
                if raw_name in defined_ctes and not tbl.db:
                    local_ctes.add(alias)
                    continue
                ds = _resolve_sql_table(tbl, table_lookup)
                if ds is None:
                    findings.append(
                        _error(
                            "$.transformation.sql",
                            "unclosed_table",
                            f"SQL references table {tbl.sql()!r}, which is not in `physical.datasets`",
                        )
                    )
                    continue
                base_tables_in_scope.append(ds)
                if alias:
                    alias_to_ds[alias] = ds
                alias_to_ds[ds.qualified_name.lower()] = ds
                if is_joined or (joins and any((j.args.get("kind") or "").upper() != "CROSS" for j in joins)):
                    joined_base_datasets.add(ds.node_id)

            # Check columns directly owned by this SELECT (skip nested subqueries handled in their own Select).
            for col in select.find_all(exp.Column):
                # Ensure this column belongs to this Select (not an inner nested Select).
                parent_sel = col.find_ancestor(exp.Select)
                if parent_sel is not select:
                    continue
                col_name = col.name
                if not col_name or col_name == "*":
                    continue
                qualifier = col.table.lower() if col.table else ""
                target_ds: Dataset | None = None
                if qualifier:
                    if qualifier in local_ctes:
                        continue
                    target_ds = alias_to_ds.get(qualifier)
                elif len(base_tables_in_scope) == 1 and not local_ctes:
                    target_ds = base_tables_in_scope[0]

                if target_ds is not None:
                    allowed = {c.name for c in target_ds.columns or []} | _dataset_grain_columns(target_ds)
                    if col_name not in allowed:
                        findings.append(
                            _error(
                                "$.transformation.sql",
                                "unclosed_column",
                                f"SQL references column {col.sql()!r} on dataset {target_ds.node_id!r}, "
                                "which is not listed in Layer 2 `physical.datasets[].columns` or `grain`",
                            )
                        )
                    else:
                        sql_referenced_cols.add((target_ds.node_id, col_name))

    # Join proof checks
    if non_cross_join_count > 0 and len(tr.join_proofs) < non_cross_join_count:
        findings.append(
            _error(
                "$.transformation.join_proofs",
                "missing_join_proof",
                f"SQL contains {non_cross_join_count} non-CROSS JOIN(s) but only {len(tr.join_proofs)} `join_proofs` entry/entries",
            )
        )

    valid_cte_names = defined_ctes | {"final"}
    used_edge_ids: set[str] = set()
    for idx, proof in enumerate(tr.join_proofs):
        loc = f"$.transformation.join_proofs[{idx}]"
        if proof.cte.lower() not in valid_cte_names:
            findings.append(
                _error(
                    f"{loc}.cte",
                    "unknown_cte",
                    f"join_proof cites CTE {proof.cte!r}, which is not defined in `transformation.sql`",
                )
            )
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
        elif proof.proof == "conformed_identity":
            if not proof.identity_id:
                findings.append(
                    _error(f"{loc}.identity_id", "missing_identity_id", "`conformed_identity` proof requires `identity_id`")
                )
            elif proof.identity_id not in entities:
                findings.append(
                    AkgFinding(
                        location=f"{loc}.identity_id",
                        rule="dangling_reference",
                        severity=dangling,
                        message=f"join_proof cites identity_id {proof.identity_id!r}, not in `logical.entities`",
                    )
                )
        elif proof.proof in ("polymorphic_guard", "domain_range"):
            if not proof.columns:
                findings.append(
                    AkgFinding(
                        location=f"{loc}.columns",
                        rule="missing_proof_columns",
                        severity="warning",
                        message=f"`{proof.proof}` proof should list the participating `columns`",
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
        if binding.gap_id is not None and binding.gap_id not in (document.gaps or {}):
            findings.append(
                AkgFinding(
                    location=f"$.transformation.param_bindings[{idx}].gap_id",
                    rule="dangling_reference",
                    severity=dangling,
                    message=f"param binding cites gap_id {binding.gap_id!r}, which is not in `gaps`",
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
        if cg.cte.lower() not in valid_cte_names:
            findings.append(
                _error(
                    f"$.transformation.cte_grains[{idx}].cte",
                    "unknown_cte",
                    f"cte_grains names {cg.cte!r}, which is not a CTE in `transformation.sql`",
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

    # Dead-column pruning warning on resolved AKGs
    for ds in datasets.values():
        grain_cols = _dataset_grain_columns(ds)
        for col in ds.columns or []:
            key = (ds.node_id, col.name)
            if key not in sql_referenced_cols and key not in edge_referenced_cols and col.name not in grain_cols:
                findings.append(
                    AkgFinding(
                        location=f"{dataset_location(ds.node_id)}.columns[{col.name!r}]",
                        rule="unused_column",
                        severity="warning",
                        message=f"column {col.name!r} is listed in Layer 2 but not referenced in `transformation.sql`, edges, or grain",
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
