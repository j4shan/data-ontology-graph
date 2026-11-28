"""Render a two-layer AKG document as read-only Markdown for human review.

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
    edges = physical.get("edges") or []

    alias = _aliases(datasets, edges)
    lines = [f"# {payload['question']}", ""]
    if payload.get("objective"):
        lines += [f"**Objective:** {payload['objective']}", ""]
    status = f"**Status:** {payload['status']}"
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
                lines.append(f"| {entity['name']} | `{identity_id}` | {role} | {note} |")
            lines.append("")
        if links:
            lines += ["### Entity links", ""]
            for link in links:
                left = entities.get(link["from_identity_id"], {}).get("name", link["from_identity_id"])
                right = entities.get(link["to_identity_id"], {}).get("name", link["to_identity_id"])
                lines.append(f"- **{left} → {right}** (`{link['from_identity_id']}` → `{link['to_identity_id']}`)")
                if link.get("multiplicities") or link.get("match_existences"):
                    mult = ", ".join(link.get("multiplicities") or []) or "—"
                    exist = ", ".join(link.get("match_existences") or []) or "—"
                    common = link.get("common_dataset_count")
                    common_text = f" across {common} common dataset(s)" if common is not None else ""
                    lines.append(f"  - Derived: multiplicity [{mult}], match existence [{exist}]{common_text}")
                if link.get("stated"):
                    stated = link["stated"]
                    desc = "; ".join(stated["descriptions"])
                    lines.append(
                        f"  - Stated (`{stated['id']}`): {desc} "
                        f"({stated['multiplicity']}, {stated['match_existence']} / {stated['reverse_match_existence']})"
                    )
                realizing = [alias.get(nid, nid) for nid in link.get("realizing_node_ids") or []]
                lines.append(f"  - Realized by: {', '.join(realizing) if realizing else 'none (unmapped)'}")
                if (link.get("usage") or {}).get("note"):
                    lines.append(f"  - Note: {link['usage']['note']}")
            lines.append("")

    lines += [
        "## Physical layer",
        "",
        "| Alias | Dataset | Source | Grain | Role |",
        "| --- | --- | --- | --- | --- |",
    ]
    for node_id, dataset in datasets.items():
        role = (dataset.get("usage") or {}).get("role") or "—"
        lines.append(
            f"| {alias[node_id]} | `{dataset['qualified_name']}` | "
            f"{_source(dataset['accessor'])} | {_grain(dataset.get('grain'))} | {role} |"
        )
    lines.append("")

    column_rows = []
    for node_id, dataset in datasets.items():
        for column in dataset.get("columns") or []:
            use = column.get("usage") or {}
            roles = use.get("as")
            if isinstance(roles, list):
                usage = ", ".join(roles)
            else:
                usage = roles or "—"
            if use.get("predicate"):
                usage += f" [{use['predicate']}]"
            if use.get("note"):
                usage += f" ({use['note']})"
            column_rows.append(f"| {alias[node_id]}.{column['name']} | {column.get('description', '')} | {usage} |")
    if column_rows:
        lines += ["### Columns", "", "| Column | Description | Usage |", "| --- | --- | --- |"]
        lines += column_rows + [""]

    notes = [
        f"- **{alias[node_id]}:** {dataset['usage']['note']}"
        for node_id, dataset in datasets.items()
        if (dataset.get("usage") or {}).get("note")
    ]
    if notes:
        lines += ["### Dataset notes", "", *notes, ""]

    if edges:
        lines += ["## Directed edges", ""]
        for edge in edges:
            lines += _edge(edge, alias) + [""]

    comparisons = payload.get("comparisons") or {}
    if comparisons:
        lines += ["## Comparisons", ""]
        for key, comparison in comparisons.items():
            anchors = ", ".join(alias.get(node_id, node_id) for node_id in comparison["anchors"])
            alignments = []
            for align_key in comparison["align_on"]:
                cols = " = ".join(
                    f"{alias.get(c['node_id'], c['node_id'])}"
                    + (f"[{c['role']}]" if c.get("role") else "")
                    + f".{c['column']}"
                    for c in align_key["columns"]
                )
                details = [part for part in (align_key.get("condition"), align_key.get("predicate")) if part]
                if details:
                    cols += f" ({'; '.join(details)})"
                alignments.append(cols)
            line = f"- **{key}:** {comparison['comparison']} of {anchors} aligned on {'; '.join(alignments)}"
            if comparison.get("note"):
                line += f" — {comparison['note']}"
            lines.append(line)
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
                involved_parts.append(
                    "links "
                    + ", ".join(f"`{item['from_identity_id']}->{item['to_identity_id']}`" for item in gap["logical_links"])
                )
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


def _source(accessor: dict) -> str:
    endpoint = accessor["endpoint"].replace("|", "\\|")
    return f"{accessor['kind']} `{endpoint}`"


def _grain(grain: Any) -> str:
    if not isinstance(grain, dict):
        return grain or "—"
    return " · ".join(", ".join(item["dataset_columns"]) for item in grain["components"])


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
    keep = usage.get("keep")
    if keep and keep != "none":
        keep_label = {"from": left, "to": right, "both": f"{left}, {right}"}[keep]
        lines.append(f"- Keep unmatched rows of: {keep_label}")
    agg = usage.get("aggregation")
    if agg and agg != "none":
        lines.append(f"- Aggregation strategy: {agg}")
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
        return f"Each {origin} row matches {count}; some match none."
    return f"Each {origin} row matches {count}; whether every {origin} row matches is unknown."


def _columns(alias: str, columns: list[str]) -> str:
    return " + ".join(f"{alias}.{column}" for column in columns)


def _aliases(datasets: dict[str, Any], edges: list[dict[str, Any]]) -> dict[str, str]:
    node_ids = list(datasets)
    for edge in edges:
        for side in (edge["from_node_id"], edge["to_node_id"]):
            if side not in node_ids:
                node_ids.append(side)
    names = {
        node_id: datasets[node_id]["qualified_name"] if node_id in datasets else node_id
        for node_id in node_ids
    }
    short = {node_id: name.rsplit(".", 1)[-1] for node_id, name in names.items()}
    counts: dict[str, int] = {}
    for value in short.values():
        counts[value] = counts.get(value, 0) + 1
    return {
        node_id: short[node_id] if counts[short[node_id]] == 1 else names[node_id]
        for node_id in node_ids
    }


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
