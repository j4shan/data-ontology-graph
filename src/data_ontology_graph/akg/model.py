"""Two-layer Abstract Knowledge Graph (AKG) document model (Schema v1 — tuned via critic experiments).

An AKG represents the resolved data blueprint for one analytical objective on two explicit layers:
1. ``logical`` — business-term logical entities (``identity_id``) and entity links (derived
   common-dataset links and/or stated cross-entity relationships ``X<n>``), each naming the
   selected ``realizing_node_ids`` that materialize it in the dataset layer.
2. ``physical`` — realizing dataset records (with ``usage`` nested directly on each ``Column``)
   and flat named directed edges between entity definitions (``edge_id``).

Agent reasoning sits in ``.usage`` on every graph element, plus structured ``comparisons`` and
``gaps``. Every model accepts unknown keys (reported as ``info`` by ``check``).
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue, field_validator

from data_ontology_graph.model.enums import EntityUniverse, MatchExistence, Multiplicity


Status = Literal["draft", "final"]
LogicalRole = Literal["subject", "detail", "dimension", "filter", "bridge"]
DatasetRole = Literal["anchor", "detail", "dimension", "filter", "bridge"]
ColumnUse = Literal["measure", "count", "group", "filter", "flag", "time", "absence", "join", "output"]
EdgeKeep = Literal["from", "to", "both", "none"]
EdgeAggregation = Literal["none", "before_join", "after_downstream", "keep_detail"]
EdgePurpose = Literal["join", "lookup", "dimension_context"]
ComparisonKind = Literal["coverage", "difference", "co_occurrence"]
GapKind = Literal[
    "missing_link",
    "polymorphic_link",
    "metadata_unknown",
    "domain_unknown",
    "ambiguous_requirement",
]


class OpenModel(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True)


class Snapshot(OpenModel):
    api_version: str = Field(min_length=1, description="The graph API version the AKG follows.")
    version: str = Field(min_length=1, description="The snapshot version the AKG was read from.")


class GraphInfo(OpenModel):
    snapshot: Snapshot | None = Field(
        default=None, description="The served snapshot, as `graph.snapshot_info` returns it."
    )


class LogicalEntityUsage(OpenModel):
    """Business-level reasoning about one logical entity (no physical table/column names)."""

    role: LogicalRole | None = None
    note: str | None = None


class LogicalEntity(OpenModel):
    """One business-term logical entity selected for the objective."""

    identity_id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    description: str | None = None
    synonyms: list[str] | None = None
    usage: LogicalEntityUsage | None = None


class StatedLinkClaims(OpenModel):
    """Stated cross-entity relationship (`X<n>`) read in the link's direction of travel."""

    id: str = Field(min_length=1, description="Snapshot-local cross-entity relationship ID (`X<n>`).")
    descriptions: list[str] = Field(min_length=1)
    multiplicity: Multiplicity
    match_existence: MatchExistence
    reverse_match_existence: MatchExistence
    unknown_fields: list[str] | None = None


class LogicalLinkUsage(OpenModel):
    """Business-level reasoning about one logical entity link."""

    note: str | None = None


class LogicalLink(OpenModel):
    """One directed business-layer link between two logical entities."""

    from_identity_id: str = Field(min_length=1)
    to_identity_id: str = Field(min_length=1)
    multiplicities: list[Multiplicity] | None = None
    match_existences: list[MatchExistence] | None = None
    common_dataset_count: int | None = Field(default=None, ge=0)
    stated: StatedLinkClaims | None = None
    realizing_node_ids: list[str] = Field(
        description="Selected `physical.datasets` node IDs realizing this link; empty `[]` if unmapped."
    )
    usage: LogicalLinkUsage | None = None


class LogicalLayer(OpenModel):
    """Business-term logical entities and their entity links."""

    entities: list[LogicalEntity]
    links: list[LogicalLink]


class Accessor(OpenModel):
    """The dataset's path of information, as the graph service returned it."""

    kind: str = Field(min_length=1)
    endpoint: str = Field(min_length=1)
    labels: dict[str, str] | None = None
    properties: dict[str, JsonValue] | None = None


class Descriptor(OpenModel):
    display_name: str | None = None
    description: str | None = None
    synonyms: list[str] | None = None
    tags: list[str] | None = None


class ColumnUsage(OpenModel):
    """Analytical usage of one column. Use `filter` for dataset-scope WHERE; `flag` for non-filtering checks."""

    as_: ColumnUse | list[ColumnUse] = Field(alias="as")
    predicate: str | None = Field(
        default=None,
        description="Optional filter/flag predicate expression (e.g. `= 1`, `> 0`, `IN ('Warn', 'Ignore')`).",
    )
    note: str | None = None

    @field_validator("as_")
    @classmethod
    def nonempty_roles(cls, value: ColumnUse | list[ColumnUse]) -> ColumnUse | list[ColumnUse]:
        if isinstance(value, list) and not value:
            raise ValueError("`as` must be nonempty when given as a list")
        return value


class Column(OpenModel):
    id: str | None = Field(default=None, description="The column's snapshot-local ID (`C<n>`).")
    name: str = Field(min_length=1)
    description: str | None = None
    value_description: str | None = None
    synonyms: list[str] | None = None
    usage: ColumnUsage | None = None


class EntityDefinition(OpenModel):
    id: str | None = Field(default=None, description="The entity definition's snapshot-local ID (`D<n>`).")
    identity_id: str = Field(min_length=1)
    dataset_columns: list[str] = Field(min_length=1)
    entity_universe: EntityUniverse | None = None
    unique: bool | Literal["unknown"] | None = None
    total: bool | Literal["unknown"] | None = None
    conforms: bool | Literal["unknown"] | None = None
    entity_expression: list[str] | None = None
    description: str | None = None
    effective_description: str | None = None
    unknown_fields: list[str] | None = None


class DatasetUsage(OpenModel):
    """Agent reasoning about one dataset."""

    role: DatasetRole | None = None
    note: str | None = None


class Dataset(OpenModel):
    """One realizing dataset record, trimmed to the columns and definitions the objective needs."""

    node_id: str = Field(min_length=1)
    qualified_name: str = Field(min_length=1)
    accessor: Accessor
    grain: dict[str, JsonValue] | Literal["unknown"] | None = None
    descriptor: Descriptor | None = None
    unknown_fields: list[str] | None = None
    columns: list[Column] | None = None
    entity_definitions: list[EntityDefinition] | None = None
    usage: DatasetUsage | None = None


class EdgeUsage(OpenModel):
    """Agent reasoning about one concrete directed edge."""

    keep: EdgeKeep | None = Field(
        default=None,
        description="Which side's unmatched rows must survive (`from`, `to`, `both`, or `none`).",
    )
    aggregation: EdgeAggregation | None = Field(
        default=None,
        description="Fan-out handling: `none`, `before_join`, `after_downstream`, or `keep_detail`.",
    )
    role: str | None = Field(
        default=None,
        description="Optional alias/role for role-played dimensions or self-joins (e.g. `from_fiscal_year`).",
    )
    purpose: EdgePurpose | None = Field(
        default=None,
        description="Whether the edge is an active `join`, a `lookup`, or non-joining `dimension_context`.",
    )
    note: str | None = None


class DirectedEdge(OpenModel):
    """One concrete directed relationship between two entity definitions of the same logical entity."""

    edge_id: str = Field(min_length=1, description="Canonical relationship ID (`D<i>-D<j>`).")
    identity_id: str = Field(min_length=1)
    from_node_id: str = Field(min_length=1)
    from_definition_id: str = Field(min_length=1, description="Snapshot-local ID (`D<n>`) of the start definition.")
    from_columns: list[str] = Field(min_length=1)
    to_node_id: str = Field(min_length=1)
    to_definition_id: str | None = Field(
        default=None, description="Optional snapshot-local ID (`D<n>`) of the end definition."
    )
    to_columns: list[str] = Field(min_length=1)
    multiplicity: Multiplicity
    match_existence: MatchExistence
    reverse_multiplicity: Multiplicity
    reverse_match_existence: MatchExistence
    from_description: str | None = None
    to_description: str | None = None
    annotation: dict[str, JsonValue] | None = None
    usage: EdgeUsage | None = None


class PhysicalLayer(OpenModel):
    """Realizing datasets and concrete directed edges between entity definitions."""

    datasets: list[Dataset]
    edges: list[DirectedEdge]


class LogicalLinkReference(OpenModel):
    from_identity_id: str = Field(min_length=1)
    to_identity_id: str = Field(min_length=1)


class EdgeReference(OpenModel):
    from_definition_id: str = Field(
        min_length=1, description="The `id` (`D<n>`) of the entity definition the directed edge leaves."
    )
    edge_id: str = Field(min_length=1)


class ColumnReference(OpenModel):
    node_id: str = Field(min_length=1)
    column: str = Field(min_length=1)
    role: str | None = Field(
        default=None,
        description="Optional edge `role` alias when referencing a role-played dimension dataset.",
    )


class ComparisonKey(OpenModel):
    """One paired alignment key or range/conditional alignment between compared anchors."""

    columns: list[ColumnReference] = Field(min_length=2)
    identity_id: str | None = Field(
        default=None, description="Shared logical entity ID when this alignment is graph-backed."
    )
    condition: str | None = Field(
        default=None,
        description="Optional guard applied alongside equality (e.g. `party_type = 'Customer'`).",
    )
    predicate: str | None = Field(
        default=None,
        description="Replaces default column equality for range or transformed alignments (e.g. fiscal date range or month match).",
    )
    note: str | None = None


class Comparison(OpenModel):
    """Two or more anchors aligned/compared on paired keys or ranges rather than joined directly."""

    anchors: list[str] = Field(min_length=2)
    align_on: list[ComparisonKey] = Field(min_length=1)
    comparison: ComparisonKind
    note: str | None = None


class Gap(OpenModel):
    """Knowledge the objective needs that the graph cannot connect or supply."""

    kind: GapKind | None = None
    description: str = Field(min_length=1)
    logical_entities: list[str] | None = None
    logical_links: list[LogicalLinkReference] | None = None
    datasets: list[str] | None = None
    columns: list[ColumnReference] | None = None
    edges: list[EdgeReference] | None = None
    related_catalog_datasets: list[str] | None = Field(
        default=None,
        description="Catalog `node_id`s mentioned as gap context without including them in `physical.datasets`.",
    )


class AkgDocument(OpenModel):
    """Two-layer Abstract Knowledge Graph (logical + physical) serving one analytical objective."""

    status: Status
    question: str = Field(min_length=1)
    objective: str | None = None
    graph: GraphInfo | None = None
    logical: LogicalLayer
    physical: PhysicalLayer
    comparisons: dict[str, Comparison] | None = None
    gaps: dict[str, Gap] | None = None
