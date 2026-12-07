"""Resolve a two-layer AKG document against the graph it was built from.

The graph is either the running service, reached through its public JSON-RPC methods, or the
YAML intermediary, built into a snapshot and served by the same read service in process, so
both sources answer in one shape:
- ``logical.entities`` resolves against ``graph.get_entity_definitions`` (aggregated view).
- ``logical.links`` resolves against ``graph.get_entity_links`` (plus ``graph.get_dataset`` for
  ``realizing_node_ids`` membership). Explicit ``"stated": null`` is checked against the graph
  so stated cross-entity relationships cannot be silently suppressed.
- ``physical.datasets`` resolves against ``graph.get_dataset`` (skipping agent ``usage`` on
  datasets and columns).
- ``physical.edges`` resolves against ``graph.get_relationship`` read from the start endpoint.
- ``gaps[*].related_catalog_datasets`` resolves against ``graph.get_dataset`` so explanatory
  catalog references are verified without polluting ``physical.datasets``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from data_ontology_graph.akg.check import (
    AkgFinding,
    dataset_location,
    edge_location,
    entity_location,
    link_location,
)
from data_ontology_graph.builder import build_snapshot_from_yaml
from data_ontology_graph.rpc import client
from data_ontology_graph.rpc.protocol import JsonRpcDispatcher
from data_ontology_graph.service.contracts import API_VERSION
from data_ontology_graph.service.read import GraphReadService
from data_ontology_graph.service.views import split_edge_label


GraphCall = Callable[[str, dict[str, Any]], dict[str, Any]]
"""Send one JSON-RPC request and return the full response object."""

AGENT_DATASET_FIELDS = ("node_id", "usage", "stats")
AGENT_COLUMN_FIELDS = ("usage",)


class ServiceSource:
    """The graph read service, reached through one JSON-RPC call function."""

    def __init__(self, call: GraphCall) -> None:
        self._call = call

    def entity(self, identity_id: str) -> tuple[dict[str, Any] | None, str]:
        return self._result("graph.get_entity_definitions", {"identity_id": identity_id, "view": "aggregated"})

    def entity_links(self, identity_id: str) -> tuple[dict[str, dict[str, Any]] | None, str]:
        links: dict[str, dict[str, Any]] = {}
        cursor: str | None = None
        while True:
            params: dict[str, Any] = {"identity_id": identity_id, "limit": 1000}
            if cursor is not None:
                params["cursor"] = cursor
            result, error = self._result("graph.get_entity_links", params)
            if result is None:
                return None, error
            for item in result.get("links") or []:
                links[item["identity_id"]] = item
            cursor = result.get("next_cursor")
            if not cursor:
                return links, ""

    def dataset(self, node_id: str) -> tuple[dict[str, Any] | None, str]:
        return self._result("graph.get_dataset", {"node_id": node_id})

    def relationship(
        self, edge_id: str, node_id: str, columns: list[str]
    ) -> tuple[dict[str, Any] | None, str]:
        """The canonical relationship plus its directed edge leaving (`node_id`, `columns`)."""
        result, error = self._result(
            "graph.get_relationship",
            {
                "edge_id": edge_id,
                "from_node_id": node_id,
                "from_dataset_columns": columns,
                "response_format": "records",
            },
        )
        if result is None:
            return None, error
        return result, ""

    def snapshot(self) -> dict[str, Any] | None:
        return self._result("graph.snapshot_info", {})[0]

    def _result(self, method: str, params: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        response = self._call(method, params)
        if "error" in response:
            return None, response["error"]["message"]
        return response["result"], ""


GraphSource = ServiceSource


class YamlSource(ServiceSource):
    """The YAML intermediary, as one file or a directory manifest, served in process."""

    @classmethod
    def load(cls, path: Path | str) -> "YamlSource":
        snapshot, _ = build_snapshot_from_yaml(path)
        return cls(dispatcher_call(JsonRpcDispatcher(GraphReadService(snapshot))))

    def snapshot(self) -> dict[str, Any] | None:
        return {"api_version": API_VERSION}


def dispatcher_call(dispatcher: JsonRpcDispatcher) -> GraphCall:
    def call(method: str, params: dict[str, Any]) -> dict[str, Any]:
        return dispatcher.dispatch({"jsonrpc": "2.0", "id": 1, "method": method, "params": params})

    return call


def socket_call(socket_path: Path) -> GraphCall:
    def call(method: str, params: dict[str, Any]) -> dict[str, Any]:
        return client.call(socket_path, method, params)

    return call


def resolve_document(payload: dict[str, Any], source: GraphSource) -> list[AkgFinding]:
    """Return one finding per element or graph value that differs from the graph.

    ``payload`` must already pass the document checks. Only graph values present in the document
    are compared; agent fields and unknown keys are not.
    """
    findings: list[AkgFinding] = []
    recorded = (payload.get("graph") or {}).get("snapshot")
    served_snapshot = source.snapshot()
    if recorded and served_snapshot:
        for field in ("api_version", "version"):
            if field in served_snapshot and recorded.get(field) != served_snapshot[field]:
                findings.append(_mismatch(f"$.graph.snapshot.{field}", recorded.get(field), served_snapshot[field]))

    dataset_cache: dict[str, tuple[dict[str, Any] | None, str]] = {}

    def get_dataset(node_id: str) -> tuple[dict[str, Any] | None, str]:
        if node_id not in dataset_cache:
            dataset_cache[node_id] = source.dataset(node_id)
        return dataset_cache[node_id]

    logical = payload["logical"]
    for entity in logical.get("entities") or []:
        identity_id = entity["identity_id"]
        loc = entity_location(identity_id)
        record, error = source.entity(identity_id)
        if record is None:
            findings.append(_finding(loc, "unknown_element", error))
            continue
        for field in ("name", "description", "synonyms"):
            if field in entity and entity[field] is not None and entity[field] != record.get(field):
                findings.append(_mismatch(f"{loc}.{field}", entity[field], record.get(field)))

    links_cache: dict[str, tuple[dict[str, dict[str, Any]] | None, str]] = {}

    def get_links(identity_id: str) -> tuple[dict[str, dict[str, Any]] | None, str]:
        if identity_id not in links_cache:
            links_cache[identity_id] = source.entity_links(identity_id)
        return links_cache[identity_id]

    for link in logical.get("links") or []:
        from_id = link["from_identity_id"]
        to_id = link["to_identity_id"]
        loc = link_location(from_id, to_id)
        outgoing, error = get_links(from_id)
        if outgoing is None:
            findings.append(_finding(loc, "unknown_element", error))
            continue
        served_link = outgoing.get(to_id)
        if served_link is None:
            findings.append(_finding(loc, "unknown_element", f"no entity link from {from_id!r} to {to_id!r}"))
            continue
        for field in ("multiplicities", "match_existences", "common_dataset_count"):
            if field in link and link[field] is not None and link[field] != served_link.get(field):
                findings.append(_mismatch(f"{loc}.{field}", link[field], served_link.get(field)))
        if "stated" in link:
            recorded_stated = link["stated"]
            served_stated = served_link.get("stated")
            if recorded_stated is None and served_stated is not None:
                findings.append(_mismatch(f"{loc}.stated", None, served_stated))
            elif recorded_stated is not None and served_stated is None:
                findings.append(_mismatch(f"{loc}.stated", recorded_stated, None))
            elif isinstance(recorded_stated, dict) and isinstance(served_stated, dict):
                for field, value in recorded_stated.items():
                    if field in served_stated and value is not None and value != served_stated[field]:
                        findings.append(_mismatch(f"{loc}.stated.{field}", value, served_stated[field]))
        for index, node_id in enumerate(link.get("realizing_node_ids") or []):
            ref_loc = f"{loc}.realizing_node_ids[{index}]"
            record, ds_error = get_dataset(node_id)
            if record is None:
                findings.append(_finding(ref_loc, "unknown_element", ds_error))
                continue
            defs = record.get("entity_definitions") or []
            if from_id == to_id:
                count = sum(1 for item in defs if item["identity_id"] == from_id)
                if count < 2:
                    findings.append(
                        _finding(
                            ref_loc,
                            "graph_mismatch",
                            f"dataset {node_id!r} has {count} definition(s) of {from_id!r}, need at least 2 for self-link",
                        )
                    )
            else:
                present = {item["identity_id"] for item in defs}
                missing = [eid for eid in (from_id, to_id) if eid not in present]
                if missing:
                    findings.append(
                        _finding(
                            ref_loc,
                            "graph_mismatch",
                            f"dataset {node_id!r} does not define logical entity {missing!r}",
                        )
                    )

    physical = payload["physical"]
    for dataset in physical.get("datasets") or []:
        node_id = dataset["node_id"]
        loc = dataset_location(node_id)
        record, error = get_dataset(node_id)
        if record is None:
            findings.append(_finding(loc, "unknown_element", error))
            continue
        findings.extend(_compare_dataset(loc, dataset, record))

    for edge in physical.get("edges") or []:
        edge_id = edge["edge_id"]
        from_node = edge["from_node_id"]
        from_def_id = edge.get("from_definition_id")
        from_cols = edge["from_columns"]
        loc = edge_location(from_def_id, edge_id)

        rel, error = source.relationship(edge_id, from_node, from_cols)
        if rel is None:
            findings.append(_finding(loc, "unknown_element", error))
            continue

        if edge["identity_id"] != rel["identity_id"]:
            findings.append(_mismatch(f"{loc}.identity_id", edge["identity_id"], rel["identity_id"]))

        directed = dict(zip(rel["edge_fields"], rel["edge"]))
        (_, _), (expected_to_node, expected_to_cols) = split_edge_label(directed["edge"])
        if edge["to_node_id"] != expected_to_node:
            findings.append(_mismatch(f"{loc}.to_node_id", edge["to_node_id"], expected_to_node))
        if edge["to_columns"] != expected_to_cols:
            findings.append(_mismatch(f"{loc}.to_columns", edge["to_columns"], expected_to_cols))

        served_defs = {
            (item["node_id"], item["identity_id"], tuple(item["dataset_columns"])): item["id"]
            for item in rel.get("entity_definitions") or []
        }
        expected_from_def_id = served_defs.get((from_node, rel["identity_id"], tuple(from_cols)))
        if from_def_id is not None and expected_from_def_id is not None and from_def_id != expected_from_def_id:
            findings.append(_mismatch(f"{loc}.from_definition_id", from_def_id, expected_from_def_id))
        expected_to_def_id = served_defs.get((expected_to_node, rel["identity_id"], tuple(expected_to_cols)))
        if edge.get("to_definition_id") is not None and expected_to_def_id is not None:
            if edge["to_definition_id"] != expected_to_def_id:
                findings.append(_mismatch(f"{loc}.to_definition_id", edge["to_definition_id"], expected_to_def_id))

        for field in (
            "multiplicity",
            "match_existence",
            "reverse_multiplicity",
            "reverse_match_existence",
            "from_description",
            "to_description",
        ):
            if field in edge and edge[field] is not None and field in directed and edge[field] != directed[field]:
                findings.append(_mismatch(f"{loc}.{field}", edge[field], directed[field]))
        if "annotation" in edge and edge["annotation"] != rel.get("annotation"):
            findings.append(_mismatch(f"{loc}.annotation", edge["annotation"], rel.get("annotation")))

    for gap_key, gap in (payload.get("gaps") or {}).items():
        for index, node_id in enumerate(gap.get("related_catalog_datasets") or []):
            record, ds_error = get_dataset(node_id)
            if record is None:
                findings.append(
                    _finding(f"$.gaps[{gap_key!r}].related_catalog_datasets[{index}]", "unknown_element", ds_error)
                )

    return findings


def _compare_dataset(location: str, dataset: dict[str, Any], record: dict[str, Any]) -> list[AkgFinding]:
    findings: list[AkgFinding] = []
    for field, value in dataset.items():
        if field in AGENT_DATASET_FIELDS or field not in record or value is None:
            continue
        served = record[field]
        if field == "columns":
            findings.extend(
                _compare_items(
                    f"{location}.columns",
                    value,
                    served,
                    lambda item: item["name"],
                    lambda key: repr(key),
                    "column",
                    skip_fields=AGENT_COLUMN_FIELDS,
                )
            )
        elif field == "entity_definitions":
            findings.extend(
                _compare_items(
                    f"{location}.entity_definitions",
                    value,
                    served,
                    lambda item: (item["identity_id"], tuple(item["dataset_columns"])),
                    lambda key: f"{key[0]!r}, {list(key[1])!r}",
                    "entity definition",
                )
            )
        elif field in ("accessor", "descriptor") and isinstance(value, dict):
            findings.extend(
                _mismatch(f"{location}.{field}.{key}", item, served.get(key))
                for key, item in value.items()
                if key in served and item is not None and item != served[key]
            )
        elif value != served:
            findings.append(_mismatch(f"{location}.{field}", value, served))
    return findings


def _compare_items(location, items, served, key_of, label, kind, *, skip_fields=()) -> list[AkgFinding]:
    """Compare listed objects with the served ones of the same key, field by field."""
    findings: list[AkgFinding] = []
    by_key = {key_of(item): item for item in served}
    for item in items:
        key = key_of(item)
        where = f"{location}[{label(key)}]"
        if key not in by_key:
            findings.append(_finding(where, "unknown_element", f"no {kind} {label(key)}"))
            continue
        findings.extend(
            _mismatch(f"{where}.{field}", value, by_key[key].get(field))
            for field, value in item.items()
            if field not in skip_fields and field in by_key[key] and value is not None and value != by_key[key][field]
        )
    return findings


def _mismatch(location: str, actual: Any, expected: Any) -> AkgFinding:
    return _finding(location, "graph_mismatch", f"document has {actual!r}, graph has {expected!r}")


def _finding(location: str, rule: str, message: str) -> AkgFinding:
    return AkgFinding(location=location, rule=rule, severity="error", message=message)
