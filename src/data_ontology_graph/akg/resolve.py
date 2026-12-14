"""Resolve a three-layer AKG v2 document against the graph it was built from (Phase 3).

The graph is either the running service, reached through its public Phase 2 JSON-RPC methods, or
the YAML intermediary, built into a snapshot and served by the same read service in process, so
both sources answer in one shape:
- ``logical.entities`` resolves against ``graph.get_entity_definitions`` (reading the header
  regardless of ``detail_omitted``).
- ``logical.links`` and ``physical.pivots`` resolve against ``graph.get_entity_links`` called from
  ``from_identity_id`` with ``target_identity_ids`` (chunked <= 50) at ``detail="full"`` (avoiding
  ``standard`` threshold collapse and hydrating reading-oriented ``pivots``).
- ``physical.datasets``, ``realizing_node_ids``, and ``gaps[*].related_catalog_datasets`` resolve
  against ``graph.get_dataset`` at ``detail="full"``.
- ``physical.edges`` resolves against ``graph.get_relationship`` read from the start endpoint.
- ``gaps[*].logical_links`` verifies entity existence and, when ``entity_link_id`` + ``reading``
  are supplied, verifies that the cited reading exists in the served snapshot.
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
    pivot_location,
)
from data_ontology_graph.builder import build_snapshot_from_yaml
from data_ontology_graph.rpc import client
from data_ontology_graph.rpc.protocol import (
    INVALID_PARAMS,
    REQUEST_CANCELLED,
    RESOURCE_NOT_FOUND,
    JsonRpcDispatcher,
)
from data_ontology_graph.service.contracts import API_VERSION
from data_ontology_graph.service.read import GraphReadService
from data_ontology_graph.service.views import split_edge_label


GraphCall = Callable[[str, dict[str, Any]], dict[str, Any]]
"""Send one JSON-RPC request and return the full response object."""

CONTRACT_DATASET_FIELDS = (
    "qualified_name",
    "description",
    "accessor",
    "grain",
    "unknown_fields",
    "columns",
    "entity_definitions",
)
AGENT_COLUMN_FIELDS = ("usage", "note")
TARGET_CHUNK_SIZE = 50


class ServiceSource:
    """The graph read service, reached through one JSON-RPC call function."""

    _require_snapshot_version: bool = True

    def __init__(self, call: GraphCall) -> None:
        self._call = call
        self.last_error_code: int | None = None
        self._expected_snapshot: dict[str, Any] | None = None
        self.snapshot_drift: list[tuple[dict[str, Any], dict[str, Any]]] = []

    def entity(self, identity_id: str) -> tuple[dict[str, Any] | None, str]:
        return self._result("graph.get_entity_definitions", {"identity_id": identity_id})

    def entity_links(
        self, identity_id: str, target_identity_ids: list[str]
    ) -> tuple[dict[str, dict[tuple[str, str], dict[str, Any]]] | None, str]:
        """Return ``target_identity_id -> {(entity_link_id, reading): item}`` at ``detail='full'``."""
        targets = sorted(set(target_identity_ids))
        grouped: dict[str, dict[tuple[str, str], dict[str, Any]]] = {}
        for offset in range(0, len(targets), TARGET_CHUNK_SIZE):
            chunk = targets[offset : offset + TARGET_CHUNK_SIZE]
            result, error = self._result(
                "graph.get_entity_links",
                {
                    "identity_id": identity_id,
                    "detail": "full",
                    "target_identity_ids": chunk,
                },
            )
            if result is None:
                return None, error
            for group in result.get("groups") or []:
                target_id = group["identity_id"]
                bucket = grouped.setdefault(target_id, {})
                for item in group.get("links") or []:
                    bucket[(item["entity_link_id"], item["reading"])] = item
        return grouped, ""

    def dataset(self, node_id: str) -> tuple[dict[str, Any] | None, str]:
        return self._result("graph.get_dataset", {"node_id": node_id, "detail": "full"})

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

    def snapshot_checked(self) -> tuple[dict[str, Any] | None, str]:
        self.snapshot_drift = []
        result, error = self._result("graph.snapshot_info", {})
        if result is None:
            return None, error
        if not isinstance(result, dict):
            return None, "graph.snapshot_info returned a non-object result"
        api_ver = result.get("api_version")
        ver = result.get("version")
        if not isinstance(api_ver, str) or not api_ver.strip():
            return None, "graph.snapshot_info response missing valid `api_version`"
        if self._require_snapshot_version and (not isinstance(ver, str) or not ver.strip()):
            return None, "graph.snapshot_info response missing valid `version`"
        self._expected_snapshot = result
        return result, ""

    def snapshot(self) -> dict[str, Any] | None:
        return self.snapshot_checked()[0]

    def _result(self, method: str, params: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        self.last_error_code = None
        try:
            response = self._call(method, params)
        except (OSError, ValueError) as exc:
            return None, str(exc)
        if not isinstance(response, dict):
            return None, "malformed response from graph service"
        if "error" in response:
            err = response["error"]
            self.last_error_code = err.get("code") if isinstance(err, dict) else None
            msg = err.get("message", str(err)) if isinstance(err, dict) else str(err)
            return None, msg
        if "result" not in response:
            return None, "malformed response from graph service: missing `result`"
        result = response["result"]
        if not isinstance(result, dict):
            if method != "graph.snapshot_info" and self._expected_snapshot is not None and self._require_snapshot_version:
                self.snapshot_drift.append((self._expected_snapshot, {}))
            return None, "malformed response from graph service: `result` must be a JSON object"
        if (
            method != "graph.snapshot_info"
            and self._expected_snapshot is not None
        ):
            resp_snap = result.get("snapshot")
            if self._require_snapshot_version:
                if (
                    not isinstance(resp_snap, dict)
                    or not isinstance(resp_snap.get("api_version"), str)
                    or not resp_snap["api_version"].strip()
                    or not isinstance(resp_snap.get("version"), str)
                    or not resp_snap["version"].strip()
                    or resp_snap.get("api_version") != self._expected_snapshot.get("api_version")
                    or resp_snap.get("version") != self._expected_snapshot.get("version")
                ):
                    self.snapshot_drift.append(
                        (self._expected_snapshot, resp_snap if isinstance(resp_snap, dict) else {})
                    )
            elif isinstance(resp_snap, dict):
                if resp_snap.get("api_version") != self._expected_snapshot.get("api_version"):
                    self.snapshot_drift.append((self._expected_snapshot, resp_snap))
        return result, ""


GraphSource = ServiceSource


class YamlSource(ServiceSource):
    """The YAML intermediary, as one file or a directory manifest, served in process."""

    _require_snapshot_version: bool = False

    @classmethod
    def load(cls, path: Path | str) -> "YamlSource":
        snapshot, _ = build_snapshot_from_yaml(path)
        return cls(dispatcher_call(JsonRpcDispatcher(GraphReadService(snapshot))))

    def snapshot_checked(self) -> tuple[dict[str, Any] | None, str]:
        self.snapshot_drift = []
        self._expected_snapshot = {"api_version": API_VERSION}
        return {"api_version": API_VERSION}, ""

    def snapshot(self) -> dict[str, Any] | None:
        return self.snapshot_checked()[0]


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
    are compared (except nullable/defaulted link fields per system design 2.6.3); agent fields
    and unknown keys are not compared.
    """
    findings: list[AkgFinding] = []
    recorded = (payload.get("graph") or {}).get("snapshot")
    if hasattr(source, "snapshot_checked"):
        served_snapshot, snap_error = source.snapshot_checked()
    else:
        served_snapshot, snap_error = source.snapshot(), ""
    if served_snapshot is None:
        findings.append(
            _finding(
                "$.graph.snapshot",
                "snapshot_unavailable",
                snap_error or "failed to fetch snapshot metadata from graph service",
            )
        )
        return findings
    if recorded and served_snapshot:
        for field in ("api_version", "version"):
            if field in served_snapshot and recorded.get(field) != served_snapshot[field]:
                findings.append(_mismatch(f"$.graph.snapshot.{field}", recorded.get(field), served_snapshot[field]))

    entity_cache: dict[str, tuple[dict[str, Any] | None, str]] = {}

    def get_entity(identity_id: str) -> tuple[dict[str, Any] | None, str]:
        if identity_id not in entity_cache:
            entity_cache[identity_id] = source.entity(identity_id)
        return entity_cache[identity_id]

    dataset_cache: dict[str, tuple[dict[str, Any] | None, str]] = {}

    def get_dataset(node_id: str) -> tuple[dict[str, Any] | None, str]:
        if node_id not in dataset_cache:
            dataset_cache[node_id] = source.dataset(node_id)
        return dataset_cache[node_id]

    # 1. Verify logical.entities
    logical = payload["logical"]
    for entity in logical.get("entities") or []:
        identity_id = entity["identity_id"]
        loc = entity_location(identity_id)
        record, error = get_entity(identity_id)
        if record is None:
            findings.append(_finding(loc, "unknown_element", error))
            continue
        for field in ("name", "description", "synonyms"):
            if field in entity and entity[field] is not None and entity[field] != record.get(field):
                findings.append(_mismatch(f"{loc}.{field}", entity[field], record.get(field)))

    # Pre-plan all (from_id -> set[to_id]) link lookups for logical.links and gap link citations.
    logical_links = logical.get("links") or []
    needed_targets: dict[str, set[str]] = {}
    for link in logical_links:
        needed_targets.setdefault(link["from_identity_id"], set()).add(link["to_identity_id"])
    for gap in (payload.get("gaps") or {}).values():
        for link_ref in gap.get("logical_links") or []:
            if link_ref.get("entity_link_id") is not None and link_ref.get("reading") is not None:
                needed_targets.setdefault(link_ref["from_identity_id"], set()).add(link_ref["to_identity_id"])

    links_cache: dict[
        str,
        tuple[
            dict[str, dict[tuple[str, str], dict[str, Any]]] | None,
            dict[str, tuple[str, int | None]],
            str,
            int | None,
        ],
    ] = {}

    def get_links(
        from_id: str, to_id: str
    ) -> tuple[dict[tuple[str, str], dict[str, Any]] | None, str, int | None]:
        if from_id not in links_cache:
            targets = sorted(needed_targets.get(from_id, {to_id}))
            if to_id not in targets:
                targets = sorted(set(targets) | {to_id})
            grouped, error = source.entity_links(from_id, targets)
            err_code = getattr(source, "last_error_code", None)
            if (
                grouped is None
                and len(targets) > 1
                and err_code in (RESOURCE_NOT_FOUND, INVALID_PARAMS)
            ):
                per_target_grouped: dict[str, dict[tuple[str, str], dict[str, Any]]] = {}
                per_target_errors: dict[str, tuple[str, int | None]] = {}
                from_rec, from_err = get_entity(from_id)
                from_err_code = getattr(source, "last_error_code", None)
                if from_rec is None:
                    links_cache[from_id] = (None, {}, from_err, from_err_code)
                else:
                    cancelled_msg: str | None = None
                    for idx_t, tgt in enumerate(targets):
                        sub, sub_err = source.entity_links(from_id, [tgt])
                        sub_code = getattr(source, "last_error_code", None)
                        if sub is None:
                            if sub_code == REQUEST_CANCELLED:
                                cancelled_msg = sub_err
                                for rem in targets[idx_t:]:
                                    per_target_errors[rem] = (sub_err, REQUEST_CANCELLED)
                                break
                            per_target_errors[tgt] = (sub_err, sub_code)
                        elif tgt in sub:
                            per_target_grouped[tgt] = sub[tgt]
                    links_cache[from_id] = (per_target_grouped, per_target_errors, "", None)
            else:
                links_cache[from_id] = (grouped, {}, error, err_code)
        grouped, per_target_errors, error, err_code = links_cache[from_id]
        if grouped is None:
            return None, error, err_code
        if to_id in per_target_errors:
            per_err, per_code = per_target_errors[to_id]
            return None, per_err, per_code
        return grouped.get(to_id, {}), "", None

    # 2. Verify logical.links and retain resolved link items for physical.pivots verification.
    resolved_links: dict[tuple[str, str], dict[str, Any]] = {}
    links_by_key: dict[tuple[str, str], dict[str, Any]] = {}

    for link in logical_links:
        from_id = link["from_identity_id"]
        to_id = link["to_identity_id"]
        link_id = link["entity_link_id"]
        reading = link["reading"]
        link_key = (link_id, reading)
        links_by_key[link_key] = link
        loc = link_location(link_id, reading)

        group_links, error, err_code = get_links(from_id, to_id)
        if group_links is None:
            rule = "request_cancelled" if err_code == REQUEST_CANCELLED else "unknown_element"
            findings.append(_finding(loc, rule, error))
            continue

        served_link = group_links.get(link_key)
        if served_link is None:
            findings.append(
                _finding(
                    loc,
                    "unknown_element",
                    f"no entity link {link_id!r} ({reading}) from {from_id!r} to {to_id!r}",
                )
            )
            continue

        resolved_links[link_key] = served_link

        for field in (
            "relation",
            "reversed_relation",
            "multiplicity",
            "match_existence",
            "reverse_match_existence",
        ):
            if link.get(field) != served_link.get(field):
                findings.append(_mismatch(f"{loc}.{field}", link.get(field), served_link.get(field)))

        for field in ("condition", "from_label", "to_label"):
            actual = link.get(field)
            expected = served_link.get(field)
            if actual != expected:
                findings.append(_mismatch(f"{loc}.{field}", actual, expected))

        actual_unknowns = link.get("unknown_fields") or []
        expected_unknowns = served_link.get("unknown_fields") or []
        if actual_unknowns != expected_unknowns:
            findings.append(_mismatch(f"{loc}.unknown_fields", actual_unknowns, expected_unknowns))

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

    # 3. Verify physical.datasets
    physical = payload["physical"]
    for dataset in physical.get("datasets") or []:
        node_id = dataset["node_id"]
        loc = dataset_location(node_id)
        record, error = get_dataset(node_id)
        if record is None:
            findings.append(_finding(loc, "unknown_element", error))
            continue
        findings.extend(_compare_dataset(loc, dataset, record))

    # 4. Verify physical.pivots against stated hydrated pivots from get_entity_links(detail="full")
    for pivot in physical.get("pivots") or []:
        link_id = pivot["entity_link_id"]
        reading = pivot["reading"]
        node_id = pivot["node_id"]
        link_key = (link_id, reading)
        loc = pivot_location(
            link_id,
            reading,
            node_id,
            pivot["from_definition"]["id"],
            pivot["to_definition"]["id"],
        )

        served_link = resolved_links.get(link_key)
        if served_link is None:
            # The referenced logical link itself failed resolution or is dangling; skip duplicate error if already flagged.
            if link_key not in links_by_key:
                findings.append(
                    _finding(
                        loc,
                        "unknown_element",
                        f"stated pivot references logical link {link_id!r} ({reading}) not present in `logical.links`",
                    )
                )
            continue

        expected_pivots = served_link.get("pivots") or []
        actual_pivot_shape = {
            "node_id": node_id,
            "from_definition": {
                "id": pivot["from_definition"]["id"],
                "dataset_columns": pivot["from_definition"]["dataset_columns"],
            },
            "to_definition": {
                "id": pivot["to_definition"]["id"],
                "dataset_columns": pivot["to_definition"]["dataset_columns"],
            },
        }
        if actual_pivot_shape not in expected_pivots:
            findings.append(_mismatch(loc, actual_pivot_shape, expected_pivots))

    # 5. Verify physical.edges
    for edge in physical.get("edges") or []:
        edge_id = edge["edge_id"]
        from_node = edge["from_node_id"]
        from_def_id = edge.get("from_definition_id")
        from_cols = edge["from_columns"]
        loc = edge_location(from_def_id, edge_id)

        if from_def_id is None:
            findings.append(
                _finding(
                    f"{loc}.from_definition_id",
                    "missing_definition_id",
                    "`from_definition_id` is required on directed edges during graph resolution",
                )
            )

        rel, error = source.relationship(edge_id, from_node, from_cols)
        if rel is None:
            findings.append(_finding(loc, "unknown_element", error))
            continue

        if edge["identity_id"] != rel["identity_id"]:
            findings.append(_mismatch(f"{loc}.identity_id", edge["identity_id"], rel["identity_id"]))

        directed = dict(zip(rel["edge_fields"], rel["edge"]))
        (_, expected_from_cols), (expected_to_node, expected_to_cols) = split_edge_label(directed["edge"])
        if from_cols != expected_from_cols:
            findings.append(_mismatch(f"{loc}.from_columns", from_cols, expected_from_cols))
        if edge["to_node_id"] != expected_to_node:
            findings.append(_mismatch(f"{loc}.to_node_id", edge["to_node_id"], expected_to_node))
        if edge["to_columns"] != expected_to_cols:
            findings.append(_mismatch(f"{loc}.to_columns", edge["to_columns"], expected_to_cols))

        served_defs = {
            (item["node_id"], item["identity_id"], tuple(item["dataset_columns"])): item["id"]
            for item in rel.get("entity_definitions") or []
        }
        expected_from_def_id = served_defs.get((from_node, rel["identity_id"], tuple(expected_from_cols)))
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

    # 6. Verify gap catalog references (datasets and optional gap link citations)
    for gap_key, gap in (payload.get("gaps") or {}).items():
        for index, node_id in enumerate(gap.get("related_catalog_datasets") or []):
            record, ds_error = get_dataset(node_id)
            if record is None:
                findings.append(
                    _finding(f"$.gaps[{gap_key!r}].related_catalog_datasets[{index}]", "unknown_element", ds_error)
                )
        for index, link_ref in enumerate(gap.get("logical_links") or []):
            ref_loc = f"$.gaps[{gap_key!r}].logical_links[{index}]"
            from_id = link_ref["from_identity_id"]
            to_id = link_ref["to_identity_id"]
            link_id = link_ref.get("entity_link_id")
            reading = link_ref.get("reading")
            if link_id is not None and reading is not None:
                group_links, error, err_code = get_links(from_id, to_id)
                if group_links is None:
                    rule = "request_cancelled" if err_code == REQUEST_CANCELLED else "unknown_element"
                    findings.append(_finding(ref_loc, rule, error))
                elif (link_id, reading) not in group_links:
                    findings.append(
                        _finding(
                            ref_loc,
                            "unknown_element",
                            f"no entity link {link_id!r} ({reading}) from {from_id!r} to {to_id!r}",
                        )
                    )
            else:
                for side_name, side_id in (("from_identity_id", from_id), ("to_identity_id", to_id)):
                    ent_rec, ent_err = get_entity(side_id)
                    if ent_rec is None:
                        findings.append(_finding(f"{ref_loc}.{side_name}", "unknown_element", ent_err))

    drift = getattr(source, "snapshot_drift", None) or []
    if drift:
        initial_snap, changed_snap = drift[0]
        findings.append(
            _finding(
                "$.graph.snapshot",
                "snapshot_changed",
                f"graph snapshot changed during resolution from "
                f"{initial_snap.get('version')!r} (API {initial_snap.get('api_version')!r}) to "
                f"{changed_snap.get('version')!r} (API {changed_snap.get('api_version')!r}); "
                "re-run resolution against a consistent snapshot",
            )
        )

    return findings


def _compare_grain(location: str, actual: Any, served: Any) -> list[AkgFinding]:
    """Compare grain: 'unknown' or ordered `columns`, plus `description` only when supplied in AKG."""
    if actual == "unknown" or served == "unknown":
        if actual != served:
            return [_mismatch(location, actual, served)]
        return []
    if not isinstance(actual, dict) or not isinstance(served, dict):
        return [_mismatch(location, actual, served)]
    findings: list[AkgFinding] = []
    if actual.get("columns") != served.get("columns"):
        findings.append(_mismatch(f"{location}.columns", actual.get("columns"), served.get("columns")))
    if "description" in actual and actual["description"] is not None:
        if actual["description"] != served.get("description", ""):
            findings.append(
                _mismatch(f"{location}.description", actual["description"], served.get("description", ""))
            )
    return findings


def _compare_dataset(location: str, dataset: dict[str, Any], record: dict[str, Any]) -> list[AkgFinding]:
    findings: list[AkgFinding] = []
    for field, value in dataset.items():
        if field not in CONTRACT_DATASET_FIELDS or field not in record or value is None:
            continue
        served = record[field]
        if field == "grain":
            findings.extend(_compare_grain(f"{location}.grain", value, served))
        elif field == "columns":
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
        elif field == "accessor" and isinstance(value, dict):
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
