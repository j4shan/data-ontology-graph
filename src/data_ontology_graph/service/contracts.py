from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_serializer, model_validator

from data_ontology_graph.model.dataset import validate_column_set
from data_ontology_graph.model.entity_relationship import ReadingDirection
from data_ontology_graph.model.enums import EntityUniverse, MatchExistence, Multiplicity, Unknown
from data_ontology_graph.query.entity_paths import MAX_PATH_LINKS, is_symmetric_multiplicities
from data_ontology_graph.service.tables import ResponseFormat, Table
from data_ontology_graph.service.views import Detail, FieldObject


class ContractModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


Collection = Table | list[dict[str, Any]]
"""A graph-object collection: a table by default, or records with ``response_format="records"``."""


API_VERSION = "1"
"""The graph API contract version."""

ConditionFilter = Literal["any", "none"]
ConvergingPhase = Literal["to_one", "from_one", "either"]


def _canonical_distinct_limit(values: list[str], label: str) -> list[str]:
    selected = sorted(set(values))
    if len(selected) > 50:
        raise ValueError(f"{label} allows at most 50 distinct logical entities")
    return selected


def _reject_removed_or_misplaced(
    data: Any,
    hints: dict[str, str],
) -> Any:
    if isinstance(data, dict):
        for key, hint in hints.items():
            if key in data:
                raise ValueError(f"unsupported parameter {key!r}: {hint}")
        if data.get("detail") == "essential":
            raise ValueError(
                "detail level 'essential' was removed; use 'standard' (default) or 'full'"
            )
    return data


# ---- Shared envelope & lookup models -------------------------------------------------------------


class SnapshotInfo(ContractModel):
    api_version: str = API_VERSION
    version: str
    node_count: int
    entity_definition_count: int
    identity_count: int
    entity_relationship_count: int
    entity_link_count: int


SearchKind = Literal["identity", "dataset", "entity_definition", "column"]
SearchCell = str | list[str] | None


class SearchGroup(ContractModel):
    """Search results for one kind as two header-keyed row tables joined by ``key``."""

    kind: SearchKind
    truncated: bool
    subject_row_header: list[str]
    subject_rows: list[list[SearchCell]]
    match_row_header: list[str]
    match_rows: list[list[str]]


class SearchRequest(ContractModel):
    query: str = Field(min_length=1)
    kind: list[SearchKind] | None = Field(default=None, min_length=1)
    limit: int = Field(default=50, ge=1, le=1000)

    @model_validator(mode="before")
    @classmethod
    def reject_removed_kind(cls, data: Any) -> Any:
        if isinstance(data, dict):
            raw_kind = data.get("kind")
            if isinstance(raw_kind, list) and "entity_relationship" in raw_kind:
                raise ValueError(
                    "search kind 'entity_relationship' was removed; search 'identity' and call "
                    "graph.get_entity_links to inspect stated entity links"
                )
        return data


class SearchResponse(ContractModel):
    snapshot: SnapshotInfo
    query: str
    normalized_query: str
    groups: list[SearchGroup]
    truncated: bool


# ---- get_entity_definitions ----------------------------------------------------------------------


class EntityDefinitionsRequest(ContractModel):
    identity_id: str = Field(min_length=1)
    entity_universe: list[EntityUniverse] | None = Field(default=None, min_length=1)
    target_identity_ids: list[Annotated[str, Field(min_length=1)]] = Field(default_factory=list)
    response_format: ResponseFormat = "table"

    @model_validator(mode="before")
    @classmethod
    def check_removed_params(cls, data: Any) -> Any:
        return _reject_removed_or_misplaced(
            data,
            {
                "limit": "paging was removed; narrow with target_identity_ids or inspect chosen node_ids with graph.get_dataset",
                "cursor": "cursors were removed; narrow with target_identity_ids or inspect chosen node_ids with graph.get_dataset",
                "view": "view selection was removed; the server collapses automatically above its fixed threshold",
                "dataset_threshold": "thresholds are fixed server settings and cannot be overridden per request",
            },
        )

    @field_validator("target_identity_ids")
    @classmethod
    def canonical_targets(cls, values: list[str]) -> list[str]:
        return _canonical_distinct_limit(values, "target_identity_ids")

    @field_validator("entity_universe")
    @classmethod
    def canonical_universes(cls, values: list[EntityUniverse] | None) -> list[EntityUniverse] | None:
        return sorted(set(values)) if values is not None else None


class EntityDefinitionsResponse(ContractModel):
    snapshot: SnapshotInfo
    identity_id: str
    name: str
    description: str
    synonyms: list[str]
    entity_universe: list[EntityUniverse] | None
    target_identity_ids: list[str]
    dataset_count: int
    primary_definition_count: int
    qualifying_definition_count: int
    threshold: int
    detail_omitted: bool
    entity_definitions: Collection | None = None
    datasets: Collection | None = None
    summary: list[tuple[str, int]] | None = None

    @model_serializer(mode="wrap")
    def omit_absent_sections(self, handler: Any) -> dict[str, Any]:
        data = handler(self)
        for key in ("entity_definitions", "datasets", "summary"):
            if key in data and data[key] is None:
                del data[key]
        return data


# ---- get_dataset ---------------------------------------------------------------------------------


class DatasetRequest(ContractModel):
    node_id: str = Field(min_length=1)
    detail: Detail = "standard"
    column_names: list[Annotated[str, Field(min_length=1, pattern=r"\S")]] | None = Field(
        default=None, min_length=1
    )
    column_query: str | None = Field(default=None, min_length=1)
    identity_ids: list[Annotated[str, Field(min_length=1)]] | None = Field(default=None, min_length=1)

    @model_validator(mode="before")
    @classmethod
    def check_removed_detail(cls, data: Any) -> Any:
        return _reject_removed_or_misplaced(data, {})

    @field_validator("column_query")
    @classmethod
    def non_blank_column_query(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        if not stripped:
            raise ValueError("column_query must not be blank")
        return stripped

    @field_validator("column_names")
    @classmethod
    def unique_column_names(cls, values: list[str] | None) -> list[str] | None:
        return list(dict.fromkeys(values)) if values is not None else None

    @field_validator("identity_ids")
    @classmethod
    def canonical_identities(cls, values: list[str] | None) -> list[str] | None:
        return sorted(set(values)) if values is not None else None


class DatasetDetail(ContractModel):
    """Dataset lookup record in Phase 1 shape with bounded ``standard`` fallback (2.4.4)."""

    snapshot: SnapshotInfo
    node_id: str
    qualified_name: str
    description: str
    accessor: dict[str, Any]
    grain: dict[str, Any] | Unknown
    unknown_fields: list[str]
    detail: Detail
    threshold: int
    detail_omitted: bool
    column_count: int
    entity_definition_count: int
    filtered: bool
    columns: list[dict[str, Any]] | None = None
    entity_definitions: list[dict[str, Any]] | None = None
    column_summary: list[str] | None = None
    entity_definition_summary: list[tuple[str, list[str]]] | None = None

    @model_serializer(mode="wrap")
    def omit_absent_sections(self, handler: Any) -> dict[str, Any]:
        data = handler(self)
        for key in ("columns", "entity_definitions", "column_summary", "entity_definition_summary"):
            if key in data and data[key] is None:
                del data[key]
        return data


# ---- get_relationship ----------------------------------------------------------------------------


class RelationshipRequest(ContractModel):
    edge_id: str = Field(min_length=1)
    from_node_id: str | None = Field(default=None, min_length=1)
    from_dataset_columns: list[str] | None = Field(default=None, min_length=1)
    response_format: ResponseFormat = "table"

    @field_validator("from_dataset_columns")
    @classmethod
    def valid_from_columns(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        return validate_column_set(value, label="from_dataset_columns")

    @model_validator(mode="after")
    def columns_need_a_dataset(self) -> "RelationshipRequest":
        if self.from_dataset_columns is not None and self.from_node_id is None:
            raise ValueError("from_dataset_columns requires from_node_id")
        return self


class RelationshipDetail(ContractModel):
    snapshot: SnapshotInfo
    edge_id: str
    identity_id: str
    endpoint_a: dict[str, Any]
    endpoint_b: dict[str, Any]
    a_to_b: dict[str, Any]
    b_to_a: dict[str, Any]
    unknown_fields: list[str]
    annotation: dict[str, Any] | None
    from_node_id: str | None = None
    from_dataset_columns: list[str] | None = None
    edge_fields: list[str] | None = None
    edge: list[Any] | None = None
    datasets: Collection
    entity_definitions: Collection


# ---- get_dataset_edges ---------------------------------------------------------------------------


class DatasetEdgesRequest(ContractModel):
    node_id: str = Field(min_length=1)
    detail: Detail = "standard"
    fields: dict[FieldObject, list[str]] = Field(default_factory=dict)
    response_format: ResponseFormat = "table"
    identity_id: str | None = Field(default=None, min_length=1)
    from_dataset_columns: list[str] | None = Field(default=None, min_length=1)
    target_identity_ids: list[Annotated[str, Field(min_length=1)]] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def check_removed_params(cls, data: Any) -> Any:
        return _reject_removed_or_misplaced(
            data,
            {
                "limit": "paging was removed; narrow with target_identity_ids or use detail='full' with a selector",
                "cursor": "cursors were removed; narrow with target_identity_ids or use detail='full' with a selector",
                "view": "view selection was removed; the server collapses automatically above its fixed threshold",
                "fan_out_threshold": "thresholds are fixed server settings and cannot be overridden per request",
            },
        )

    @field_validator("from_dataset_columns")
    @classmethod
    def valid_from_columns(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        return validate_column_set(value, label="from_dataset_columns")

    @field_validator("target_identity_ids")
    @classmethod
    def canonical_targets(cls, values: list[str]) -> list[str]:
        return _canonical_distinct_limit(values, "target_identity_ids")

    @model_validator(mode="after")
    def validate_selectors(self) -> "DatasetEdgesRequest":
        if self.from_dataset_columns is not None and self.identity_id is None:
            raise ValueError("from_dataset_columns requires identity_id")
        if self.detail == "full":
            has_selector = bool(self.target_identity_ids) or (
                self.identity_id is not None and self.from_dataset_columns is not None
            )
            if not has_selector:
                raise ValueError(
                    "detail='full' on graph.get_dataset_edges requires a selector: "
                    "non-empty target_identity_ids, or both identity_id and from_dataset_columns"
                )
        return self


class DatasetEdgesResponse(ContractModel):
    snapshot: SnapshotInfo
    node_id: str
    identity_id: str | None
    from_dataset_columns: list[str] | None
    target_identity_ids: list[str]
    detail: Detail
    fields: dict[str, list[str]]
    edge_count: int
    fan_out_count: int
    threshold: int
    detail_omitted: bool
    edge_fields: list[str] | None = None
    datasets: Collection | None = None
    edge_groups: list[dict[str, Any]] | None = None
    columns: Table | None = None
    entity_definitions: Table | None = None
    summary: list[tuple[str, int, int]] | None = None

    @model_serializer(mode="wrap")
    def omit_absent_sections(self, handler: Any) -> dict[str, Any]:
        data = handler(self)
        for key in ("edge_fields", "datasets", "edge_groups", "columns", "entity_definitions", "summary"):
            if key in data and data[key] is None:
                del data[key]
        return data


# ---- get_entity_links ----------------------------------------------------------------------------


class EntityLinksRequest(ContractModel):
    """Stated entity links incident to one logical entity (system design 2.3.12)."""

    identity_id: str = Field(min_length=1)
    detail: Detail = "standard"
    multiplicity: list[Multiplicity] | None = Field(default=None, min_length=1, max_length=5)
    match_existence: list[MatchExistence] | None = Field(default=None, min_length=1, max_length=3)
    condition: ConditionFilter = "any"
    avoid_identity_ids: list[Annotated[str, Field(min_length=1)]] = Field(default_factory=list)
    target_identity_ids: list[Annotated[str, Field(min_length=1)]] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def check_removed_params(cls, data: Any) -> Any:
        return _reject_removed_or_misplaced(
            data,
            {
                "link_kinds": "link_kinds was removed; graph.get_entity_links returns stated links only",
                "limit": "paging was removed; narrow with target_identity_ids or use detail='full' with target_identity_ids",
                "cursor": "cursors were removed; narrow with target_identity_ids or use detail='full' with target_identity_ids",
            },
        )

    @field_validator("target_identity_ids")
    @classmethod
    def canonical_targets(cls, values: list[str]) -> list[str]:
        return _canonical_distinct_limit(values, "target_identity_ids")

    @field_validator("avoid_identity_ids")
    @classmethod
    def canonical_avoid(cls, values: list[str]) -> list[str]:
        return _canonical_distinct_limit(values, "avoid_identity_ids")

    @model_validator(mode="after")
    def consistent_filters(self) -> "EntityLinksRequest":
        if self.identity_id in self.avoid_identity_ids:
            raise ValueError("avoid_identity_ids must not contain identity_id")
        if set(self.target_identity_ids) & set(self.avoid_identity_ids):
            raise ValueError("target_identity_ids and avoid_identity_ids must be disjoint")
        if self.detail == "full" and not self.target_identity_ids:
            raise ValueError(
                "detail='full' on graph.get_entity_links requires non-empty target_identity_ids"
            )
        return self


class PivotDefinitionRef(ContractModel):
    id: str
    dataset_columns: list[str]


class HydratedPivot(ContractModel):
    """One stated pivot hydrated in the reading direction (``from -> to``)."""

    node_id: str
    from_definition: PivotDefinitionRef
    to_definition: PivotDefinitionRef


class EntityLinkReadingItem(ContractModel):
    """One stated entity link in a specific reading direction (``from -> to``)."""

    entity_link_id: str
    reading: ReadingDirection
    relation: str
    reversed_relation: bool
    condition: str | None
    from_label: str | None
    to_label: str | None
    multiplicity: Multiplicity
    match_existence: MatchExistence
    reverse_match_existence: MatchExistence
    unknown_fields: list[str]
    pivots: list[HydratedPivot] | None = None

    @model_serializer(mode="wrap")
    def omit_pivots_when_standard(self, handler: Any) -> dict[str, Any]:
        data = handler(self)
        if data.get("pivots") is None:
            data.pop("pivots", None)
        return data


class EntityLinkGroup(ContractModel):
    identity_id: str
    name: str
    link_count: int
    links: list[EntityLinkReadingItem]


class EntityLinksResponse(ContractModel):
    snapshot: SnapshotInfo
    identity_id: str
    name: str
    detail: Detail
    related_entity_count: int
    link_count: int
    threshold: int
    detail_omitted: bool
    groups: list[EntityLinkGroup] | None = None
    summary: list[tuple[str, int]] | None = None

    @model_serializer(mode="wrap")
    def omit_absent_sections(self, handler: Any) -> dict[str, Any]:
        data = handler(self)
        for key in ("groups", "summary"):
            if key in data and data[key] is None:
                del data[key]
        return data


# ---- Path search requests (3 dedicated methods, §5.3) --------------------------------------------


_REMOVED_PATH_HINTS = {
    "participation": (
        "participation was removed; use graph.find_independent_routes for separate legs or "
        "graph.find_connecting_subgraphs for connecting subgraphs"
    ),
    "shape": (
        "shape was removed; use graph.find_paths (with via_identity_ids) for a shared route or "
        "graph.find_independent_routes for independent legs"
    ),
    "link_kinds": "link_kinds was removed; path search traverses stated entity links only",
    "exclude_restatements": "exclude_restatements was removed; path search operates in the logical layer",
    "cursor": "cursors were removed; narrow with filters or adjust limit (up to 200)",
}


def _validate_distinct_endpoints(source: str, target: str) -> None:
    if source == target:
        raise ValueError(
            "source_identity_id and target_identity_id must differ; to inspect self links, call "
            f"graph.get_entity_links with identity_id={source!r} and target_identity_ids=[{source!r}]"
        )


class FindPathsRequest(ContractModel):
    """Single route from source to target, optionally visiting 0–3 via entities (2.3.6)."""

    source_identity_id: str = Field(min_length=1)
    target_identity_id: str = Field(min_length=1)
    max_links: int = Field(default=2, ge=1, le=MAX_PATH_LINKS)
    via_identity_ids: list[Annotated[str, Field(min_length=1)]] = Field(
        default_factory=list, max_length=3
    )
    multiplicity: list[Multiplicity] | None = Field(default=None, min_length=1, max_length=5)
    match_existence: list[MatchExistence] | None = Field(default=None, min_length=1, max_length=3)
    order: Literal["any", "converging"] = "any"
    condition: ConditionFilter = "any"
    self_links: bool = False
    avoid_identity_ids: list[Annotated[str, Field(min_length=1)]] = Field(default_factory=list)
    limit: int = Field(default=50, ge=1, le=200)

    @field_validator("avoid_identity_ids")
    @classmethod
    def canonical_avoid(cls, values: list[str]) -> list[str]:
        return _canonical_distinct_limit(values, "avoid_identity_ids")

    @model_validator(mode="before")
    @classmethod
    def check_misplaced_params(cls, data: Any) -> Any:
        return _reject_removed_or_misplaced(
            data,
            {
                **_REMOVED_PATH_HINTS,
                "participant_identity_ids": (
                    "use via_identity_ids on graph.find_paths, or pass participant_identity_ids to "
                    "graph.find_independent_routes / graph.find_connecting_subgraphs"
                ),
                "k_unnamed": "k_unnamed belongs to graph.find_connecting_subgraphs",
            },
        )

    @model_validator(mode="after")
    def validate_query(self) -> "FindPathsRequest":
        _validate_distinct_endpoints(self.source_identity_id, self.target_identity_id)
        ends = {self.source_identity_id, self.target_identity_id}
        if len(set(self.via_identity_ids)) != len(self.via_identity_ids):
            raise ValueError("via_identity_ids must be distinct")
        if ends & set(self.via_identity_ids):
            raise ValueError("via_identity_ids must not contain source_identity_id or target_identity_id")
        if (ends | set(self.via_identity_ids)) & set(self.avoid_identity_ids):
            raise ValueError("avoid_identity_ids must not contain source, target, or a via entity")
        if self.max_links < len(self.via_identity_ids) + 1:
            raise ValueError(
                f"max_links ({self.max_links}) must be at least len(via_identity_ids) + 1 "
                f"({len(self.via_identity_ids) + 1})"
            )
        return self


class FindIndependentRoutesRequest(ContractModel):
    """Separate route from source to target through each of 2–3 participants (2.3.6)."""

    source_identity_id: str = Field(min_length=1)
    target_identity_id: str = Field(min_length=1)
    participant_identity_ids: list[Annotated[str, Field(min_length=1)]] = Field(
        min_length=2, max_length=3
    )
    max_links: int = Field(default=2, ge=2, le=MAX_PATH_LINKS)
    multiplicity: list[Multiplicity] | None = Field(default=None, min_length=1, max_length=5)
    match_existence: list[MatchExistence] | None = Field(default=None, min_length=1, max_length=3)
    order: Literal["any", "converging"] = "any"
    condition: ConditionFilter = "any"
    self_links: bool = False
    avoid_identity_ids: list[Annotated[str, Field(min_length=1)]] = Field(default_factory=list)
    limit: int = Field(default=50, ge=1, le=200)

    @field_validator("avoid_identity_ids")
    @classmethod
    def canonical_avoid(cls, values: list[str]) -> list[str]:
        return _canonical_distinct_limit(values, "avoid_identity_ids")

    @model_validator(mode="before")
    @classmethod
    def check_misplaced_params(cls, data: Any) -> Any:
        return _reject_removed_or_misplaced(
            data,
            {
                **_REMOVED_PATH_HINTS,
                "via_identity_ids": "via_identity_ids belongs to graph.find_paths; use participant_identity_ids here",
                "k_unnamed": "k_unnamed belongs to graph.find_connecting_subgraphs",
            },
        )

    @model_validator(mode="after")
    def validate_query(self) -> "FindIndependentRoutesRequest":
        _validate_distinct_endpoints(self.source_identity_id, self.target_identity_id)
        ends = {self.source_identity_id, self.target_identity_id}
        if len(set(self.participant_identity_ids)) != len(self.participant_identity_ids):
            raise ValueError("participant_identity_ids must be distinct")
        if ends & set(self.participant_identity_ids):
            raise ValueError(
                "participant_identity_ids must not contain source_identity_id or target_identity_id"
            )
        if (ends | set(self.participant_identity_ids)) & set(self.avoid_identity_ids):
            raise ValueError(
                "avoid_identity_ids must not contain source, target, or a participant"
            )
        self.participant_identity_ids = sorted(self.participant_identity_ids)
        return self


class FindConnectingSubgraphsRequest(ContractModel):
    """Undirected connected subgraph holding source, target, 1–3 participants, and <= k_unnamed bridges."""

    source_identity_id: str = Field(min_length=1)
    target_identity_id: str = Field(min_length=1)
    participant_identity_ids: list[Annotated[str, Field(min_length=1)]] = Field(
        min_length=1, max_length=3
    )
    k_unnamed: int = Field(default=0, ge=0, le=2)
    multiplicity: list[Multiplicity] | None = Field(default=None, min_length=1, max_length=5)
    condition: ConditionFilter = "any"
    avoid_identity_ids: list[Annotated[str, Field(min_length=1)]] = Field(default_factory=list)
    limit: int = Field(default=50, ge=1, le=200)

    @field_validator("avoid_identity_ids")
    @classmethod
    def canonical_avoid(cls, values: list[str]) -> list[str]:
        return _canonical_distinct_limit(values, "avoid_identity_ids")

    @model_validator(mode="before")
    @classmethod
    def check_misplaced_params(cls, data: Any) -> Any:
        return _reject_removed_or_misplaced(
            data,
            {
                **_REMOVED_PATH_HINTS,
                "via_identity_ids": "via_identity_ids belongs to graph.find_paths; use participant_identity_ids here",
                "match_existence": "match_existence is directional and belongs to graph.find_paths or graph.find_independent_routes",
                "order": "order is directional and belongs to graph.find_paths or graph.find_independent_routes",
                "max_links": "max_links belongs to graph.find_paths or graph.find_independent_routes; use k_unnamed here",
                "self_links": "self_links belongs to graph.find_paths or graph.find_independent_routes",
            },
        )

    @model_validator(mode="after")
    def validate_query(self) -> "FindConnectingSubgraphsRequest":
        _validate_distinct_endpoints(self.source_identity_id, self.target_identity_id)
        ends = {self.source_identity_id, self.target_identity_id}
        if len(set(self.participant_identity_ids)) != len(self.participant_identity_ids):
            raise ValueError("participant_identity_ids must be distinct")
        if ends & set(self.participant_identity_ids):
            raise ValueError(
                "participant_identity_ids must not contain source_identity_id or target_identity_id"
            )
        if (ends | set(self.participant_identity_ids)) & set(self.avoid_identity_ids):
            raise ValueError(
                "avoid_identity_ids must not contain source, target, or a participant"
            )
        if self.multiplicity is not None and not is_symmetric_multiplicities(
            frozenset(self.multiplicity)
        ):
            raise ValueError(
                "graph.find_connecting_subgraphs requires a direction-symmetric multiplicity set "
                "(include both '1:many' and 'many:1', or neither)"
            )
        self.participant_identity_ids = sorted(self.participant_identity_ids)
        return self


# ---- Path search responses -----------------------------------------------------------------------


class StepLink(ContractModel):
    entity_link_id: str
    reading: ReadingDirection
    relation: str
    reversed_relation: bool
    condition: str | None
    from_label: str | None
    to_label: str | None
    multiplicity: Multiplicity
    match_existence: MatchExistence
    reverse_match_existence: MatchExistence
    unknown_fields: list[str]
    is_best: bool
    phase: ConvergingPhase | None = None

    @model_serializer(mode="wrap")
    def omit_absent_phase(self, handler: Any) -> dict[str, Any]:
        data = handler(self)
        if data.get("phase") is None:
            data.pop("phase", None)
        return data


class PathStep(ContractModel):
    from_identity_id: str
    to_identity_id: str
    link_count: int
    excluded_link_count: int
    links: list[StepLink] | None = None

    @model_serializer(mode="wrap")
    def omit_links_when_collapsed(self, handler: Any) -> dict[str, Any]:
        data = handler(self)
        if data.get("links") is None:
            data.pop("links", None)
        return data


class PathRouteResult(ContractModel):
    rank: int
    tie_group: int
    entities: list[str]
    steps: list[PathStep]


class RouteLeg(ContractModel):
    participant_identity_id: str
    entities: list[str]
    steps: list[PathStep]


class IndependentRoutesResult(ContractModel):
    rank: int
    tie_group: int
    distinct_pair_count: int
    alternative_leg_sets: int
    legs: list[RouteLeg]


class SubgraphPair(ContractModel):
    endpoints: tuple[str, str]
    link_count: int
    excluded_link_count: int
    links: list[StepLink] | None = None

    @model_serializer(mode="wrap")
    def omit_links_when_collapsed(self, handler: Any) -> dict[str, Any]:
        data = handler(self)
        if data.get("links") is None:
            data.pop("links", None)
        return data


class ConnectingSubgraphResult(ContractModel):
    rank: int
    tie_group: int
    entities: list[str]
    unnamed_identity_ids: list[str]
    pairs: list[SubgraphPair]


class ThroughEntity(ContractModel):
    identity_id: str
    name: str
    path_count: int


class PathFilterReport(ContractModel):
    unfiltered_total: int
    unfiltered_is_lower_bound: bool
    by_links: dict[str, int]
    fewer_links_total: int
    to_one_total: int
    to_one_is_lower_bound: bool
    from_one_total: int
    from_one_is_lower_bound: bool
    converging_total: int
    converging_is_lower_bound: bool
    always_match_total: int
    always_match_is_lower_bound: bool
    unconditional_total: int
    unconditional_is_lower_bound: bool
    through_entities: list[ThroughEntity]


class IndependentRoutesFilterReport(ContractModel):
    unfiltered_total: int
    unfiltered_is_lower_bound: bool
    to_one_total: int
    to_one_is_lower_bound: bool
    from_one_total: int
    from_one_is_lower_bound: bool
    converging_total: int
    converging_is_lower_bound: bool
    always_match_total: int
    always_match_is_lower_bound: bool
    unconditional_total: int
    unconditional_is_lower_bound: bool
    leg_counts: dict[str, int]


class ConnectingSubgraphsFilterReport(ContractModel):
    unfiltered_total: int
    unfiltered_is_lower_bound: bool
    unconditional_total: int
    unconditional_is_lower_bound: bool


class PathRelaxation(ContractModel):
    method: str | None = None
    change: dict[str, Any]
    total: int
    total_is_lower_bound: bool

    @model_serializer(mode="wrap")
    def omit_same_method(self, handler: Any) -> dict[str, Any]:
        data = handler(self)
        if data.get("method") is None:
            data.pop("method", None)
        return data


class _PathResponseBase(ContractModel):
    snapshot: SnapshotInfo
    source_identity_id: str
    target_identity_id: str
    total: int
    total_is_lower_bound: bool
    tie_group_count: int
    link_threshold: int
    distinct_link_count: int
    links_omitted: bool
    entity_names: dict[str, str]
    relaxations: list[PathRelaxation]


class FindPathsResponse(_PathResponseBase):
    results: list[PathRouteResult]
    filter_report: PathFilterReport


class FindIndependentRoutesResponse(_PathResponseBase):
    results: list[IndependentRoutesResult]
    filter_report: IndependentRoutesFilterReport


class FindConnectingSubgraphsResponse(_PathResponseBase):
    results: list[ConnectingSubgraphResult]
    filter_report: ConnectingSubgraphsFilterReport
