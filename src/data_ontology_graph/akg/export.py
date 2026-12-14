"""Render a three-layer AKG v2 document as read-only Markdown for human review.

The rendering is deterministic: the same document always yields the same text. It is never
parsed back; the JSON document stays the only source of truth.
"""

from __future__ import annotations

from typing import Any


ONE = ("1:1", "many:1")
MANY = ("1:many", "many:many")


def export_markdown(payload: dict[str, Any]) -> str:
    logical = payload["logical"]
    physical = payload["physical"]
    entities = {entity["identity_id"]: entity for entity in logical.get("entities") or []}
    links = logical.get("links") or []
    datasets = {dataset["node_id"]: dataset for dataset in physical.get("datasets") or []}
    pivots = physical.get("pivots") or []
    edges = physical.get("edges") or []

    alias = _aliases(datasets, edges, pivots)
    lines = [f"# {payload['question']}", ""]
    if payload.get("objective"):
        lines += [f"**Objective:** {payload['objective']}", ""]
    status = f"**Status:** {payload['status']} · **Resolution:** {payload.get('resolution', 'resolved')}"
    status += f" · **Logical components:** {_logical_components(entities, links)}"
    status += f" · **Physical components:** {_physical_components(datasets, edges)}"
    snapshot = (payload.get("graph") or {}).get("snapshot")
    if snapshot:
        status += f" · **Snapshot:** {snapshot['version']} (API {snapshot['api_version']})"
    lines += [status, ""]

    if entities or links:
        lines += ["## Logical layer", ""]
        if entities:
            lines += [
                "| Entity | ID | Role | Note |",
                "| --- | --- | --- | --- |",
            ]
            for identity_id, entity in entities.items():
                usage = entity.get("usage") or {}
                role = usage.get("role") or "—"
                note = usage.get("note") or entity.get("description") or "—"
                lines.append(
                    f"| {_cell(entity['name'])} | `{_cell(identity_id)}` | {_cell(role)} | {_cell(note)} |"
                )
            lines.append("")
        if links:
            lines += ["### Entity links", ""]
            for link in links:
                left = entities.get(link["from_identity_id"], {}).get("name", link["from_identity_id"])
                right = entities.get(link["to_identity_id"], {}).get("name", link["to_identity_id"])
                label_parts = []
                if link.get("from_label"):
                    label_parts.append(f"from: {link['from_label']}")
                if link.get("to_label"):
                    label_parts.append(f"to: {link['to_label']}")
                label_suffix = f" [{', '.join(label_parts)}]" if label_parts else ""
                reversed_suffix = " (reversed)" if link.get("reversed_relation") else ""
                lines.append(
                    f"- **{left} → {right}** (`{link['entity_link_id']}`, `{link['reading']}`): "
                    f"*{link['relation']}*{reversed_suffix}{label_suffix}"
                )
                if link.get("condition"):
                    lines.append(f"  - When: {link['condition']}")
                lines.append(
                    f"  - Claims: {link['multiplicity']}, "
                    f"{link['match_existence']} / {link['reverse_match_existence']}"
                )
                realizing = [
                    f"{alias[nid]} (`{nid}`)" if nid in alias and alias[nid] != nid else f"`{nid}`"
                    for nid in link.get("realizing_node_ids") or []
                ]
                lines.append(f"  - Realized by: {', '.join(realizing) if realizing else 'none (unmapped)'}")
                if (link.get("usage") or {}).get("note"):
                    lines.append(f"  - Note: {link['usage']['note']}")
            lines.append("")

    lines += [
        "## Physical layer",
        "",
        "| Alias | Node ID | Dataset | Source | Grain | Role |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for node_id, dataset in datasets.items():
        role = (dataset.get("usage") or {}).get("role") or "—"
        lines.append(
            f"| {_cell(alias[node_id])} | `{_cell(node_id)}` | `{_cell(dataset['qualified_name'])}` | "
            f"{_source(dataset['accessor'])} | {_cell(_grain(dataset.get('grain')))} | {_cell(role)} |"
        )
    lines.append("")

    column_rows = []
    for node_id, dataset in datasets.items():
        for column in dataset.get("columns") or []:
            note = column.get("note") or "—"
            column_rows.append(
                f"| {_cell(alias[node_id] + '.' + column['name'])} | "
                f"{_cell(column.get('description', ''))} | {_cell(note)} |"
            )
    if column_rows:
        lines += ["### Columns", "", "| Column | Description | Notes |", "| --- | --- | --- |"]
        lines += column_rows + [""]

    notes = [
        f"- **{alias[node_id]}:** {dataset['usage']['note']}"
        for node_id, dataset in datasets.items()
        if (dataset.get("usage") or {}).get("note")
    ]
    if notes:
        lines += ["### Dataset notes", "", *notes, ""]

    if pivots:
        lines += ["### Stated pivots", ""]
        for pivot in pivots:
            ds_name = alias.get(pivot["node_id"], pivot["node_id"])
            from_def = pivot["from_definition"]
            to_def = pivot["to_definition"]
            from_cols = ", ".join(from_def["dataset_columns"])
            to_cols = ", ".join(to_def["dataset_columns"])
            line = (
                f"- `{pivot['entity_link_id']}` ({pivot['reading']}) on **{ds_name}**: "
                f"`{from_def['id']}` [{from_cols}] → `{to_def['id']}` [{to_cols}]"
            )
            note = (pivot.get("usage") or {}).get("note")
            if note:
                line += f" — {note}"
            lines.append(line)
        lines.append("")

    if edges:
        lines += ["## Directed edges", ""]
        for edge in edges:
            lines += _edge(edge, alias) + [""]

    transformation = payload.get("transformation")
    if transformation:
        lines += ["## Transformation layer", "", "```sql", transformation["sql"].rstrip(), "```", ""]
        if transformation.get("join_proofs"):
            lines += ["### Join proofs", ""]
            for jp in transformation["join_proofs"]:
                detail = jp.get("edge_id") or jp.get("identity_id") or ", ".join(jp.get("columns") or [])
                suffix = f" ({detail})" if detail else ""
                note = f" — {jp['note']}" if jp.get("note") else ""
                lines.append(f"- `{jp['cte']}`: `{jp['left']}` ⋈ `{jp['right']}` via **{jp['proof']}**{suffix}{note}")
            lines.append("")
        if transformation.get("outputs"):
            lines += ["### Outputs", ""]
            for out in transformation["outputs"]:
                grain = out["grain"] if isinstance(out["grain"], str) else ", ".join(out["grain"]) or "scalar"
                lines.append(f"- **{out['name']}** (`{out['cte']}`, grain: `{grain}`)")
            lines.append("")

    unresolved = payload.get("unresolved_reasons") or []
    if unresolved:
        lines += ["## Unresolved reasons", ""]
        for reason in unresolved:
            lines.append(f"- {reason}")
        lines.append("")

    gaps = payload.get("gaps") or {}
    if gaps:
        lines += ["## Data gaps", ""]
        for key, gap in gaps.items():
            kind_prefix = f"[{gap['kind']}] " if gap.get("kind") else ""
            involved_parts = []
            if gap.get("logical_entities"):
                involved_parts.append("entities " + ", ".join(f"`{eid}`" for eid in gap["logical_entities"]))
            if gap.get("logical_links"):
                link_strs = []
                for item in gap["logical_links"]:
                    base = f"`{item['from_identity_id']}->{item['to_identity_id']}`"
                    if item.get("entity_link_id") and item.get("reading"):
                        base = f"`{item['entity_link_id']}:{item['reading']}` ({base})"
                    link_strs.append(base)
                involved_parts.append("links " + ", ".join(link_strs))
            if gap.get("datasets"):
                involved_parts.append("datasets " + ", ".join(alias.get(node_id, node_id) for node_id in gap["datasets"]))
            if gap.get("columns"):
                involved_parts.append(
                    "columns "
                    + ", ".join(f"{alias.get(c['node_id'], c['node_id'])}.{c['column']}" for c in gap["columns"])
                )
            if gap.get("related_catalog_datasets"):
                involved_parts.append(
                    "catalog refs " + ", ".join(f"`{nid}`" for nid in gap["related_catalog_datasets"])
                )
            suffix = f" Involves: {'; '.join(involved_parts)}." if involved_parts else ""
            lines.append(f"- **{key}:** {kind_prefix}{gap['description']}{suffix}")
        lines.append("")
    return "\n".join(lines).rstrip("\n") + "\n"


def _cell(value: Any) -> str:
    text = str(value) if value is not None else ""
    return " ".join(text.splitlines()).replace("|", "\\|")


def _source(accessor: dict) -> str:
    endpoint = _cell(accessor["endpoint"])
    return f"{_cell(accessor['kind'])} `{endpoint}`"


def _grain(grain: Any) -> str:
    if not isinstance(grain, dict):
        return grain or "—"
    return ", ".join(grain.get("columns") or [])


def _edge(edge: dict[str, Any], alias: dict[str, str]) -> list[str]:
    left = alias[edge["from_node_id"]]
    right = alias[edge["to_node_id"]]
    usage = edge.get("usage") or {}
    role_suffix = f" [as {usage['role']}]" if usage.get("role") else ""
    purpose_suffix = f" ({usage['purpose']})" if usage.get("purpose") else ""
    lines = [
        f"### {_columns(left, edge['from_columns'])} → {_columns(right, edge['to_columns'])}{role_suffix}{purpose_suffix}",
        "",
        f"- {_claim(left, right, edge['multiplicity'], edge['match_existence'])}",
        f"- {_claim(right, left, edge['reverse_multiplicity'], edge['reverse_match_existence'])}",
    ]
    if usage.get("note"):
        lines.append(f"- Note: {usage['note']}")
    return lines


def _claim(origin: str, target: str, multiplicity: str, existence: str) -> str:
    if multiplicity in ONE:
        count = ("exactly one" if existence == "always" else "at most one") + f" {target} row"
    elif multiplicity in MANY:
        count = ("one or more" if existence == "always" else "any number of") + f" {target} rows"
    else:
        count = f"an unknown number of {target} rows"
    if existence == "always":
        return f"Every {origin} row matches {count}."
    if existence == "optional":
        return f"Each {origin} row matches {count}; a row may have no match."
    return f"Each {origin} row matches {count}; whether every {origin} row matches is unknown."


def _columns(alias: str, columns: list[str]) -> str:
    return " + ".join(f"{alias}.{column}" for column in columns)


def _aliases(
    datasets: dict[str, Any],
    edges: list[dict[str, Any]],
    pivots: list[dict[str, Any]] = (),
) -> dict[str, str]:
    node_ids = list(datasets)
    for edge in edges:
        for side in (edge["from_node_id"], edge["to_node_id"]):
            if side not in node_ids:
                node_ids.append(side)
    for pivot in pivots:
        if pivot["node_id"] not in node_ids:
            node_ids.append(pivot["node_id"])
    names = {
        node_id: datasets[node_id]["qualified_name"] if node_id in datasets else node_id
        for node_id in node_ids
    }
    short = {node_id: name.rsplit(".", 1)[-1] for node_id, name in names.items()}
    short_counts: dict[str, int] = {}
    name_counts: dict[str, int] = {}
    for value in short.values():
        short_counts[value] = short_counts.get(value, 0) + 1
    for value in names.values():
        name_counts[value] = name_counts.get(value, 0) + 1
    resolved: dict[str, str] = {}
    for node_id in node_ids:
        if short_counts[short[node_id]] == 1:
            resolved[node_id] = short[node_id]
        elif name_counts[names[node_id]] == 1:
            resolved[node_id] = names[node_id]
        else:
            resolved[node_id] = node_id
    return resolved


def _count_components(nodes: list[str], pairs: list[tuple[str, str]]) -> int:
    parent = {item: item for item in nodes}

    def root(item: str) -> str:
        while parent[item] != item:
            parent[item] = parent[parent[item]]
            item = parent[item]
        return item

    for a, b in pairs:
        if a in parent and b in parent:
            parent[root(a)] = root(b)
    return len({root(item) for item in parent})


def _logical_components(entities: dict[str, Any], links: list[dict[str, Any]]) -> int:
    return _count_components(
        list(entities),
        [(link["from_identity_id"], link["to_identity_id"]) for link in links],
    )


def _physical_components(datasets: dict[str, Any], edges: list[dict[str, Any]]) -> int:
    return _count_components(
        list(datasets),
        [(edge["from_node_id"], edge["to_node_id"]) for edge in edges],
    )
