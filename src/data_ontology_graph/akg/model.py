"""Three-layer Abstract Knowledge Graph (AKG) document model (Schema v2 — Phase 3).

An AKG represents the evidence chain and transformation blueprint for one analytical objective across
three explicit layers:
1. ``logical`` — business-term logical entities (``identity_id``) and certified, conditional entity
   links cited by snapshot-local ``entity_link_id`` (``L<n>``) and ``reading`` (``forward`` or
   ``reverse``), each naming the selected ``realizing_node_ids`` that materialize it in the dataset
   layer. Dataset-derived claims are never recorded as logical link claims.
2. ``physical`` — pure catalog-grounded datasets (Phase 1/2 shape: top-level ``qualified_name`` and
   optional ``description``, ``accessor``, required row-key ``grain`` as ``{columns, description}``
   or ``"unknown"``, catalog ``columns`` as ``{id?, name, description?, note?}``, and
   ``entity_definitions`` with single ``expression``), optional stated ``pivots`` citing reading-
   oriented definition pairs (``D<n>`` and ascending column-position ``dataset_columns``), and
   concrete directed edges between entity definitions (``edge_id``).
3. ``transformation`` — proof-tagged dialect-neutral ANSI SQL ``WITH`` CTEs (validated with
   ``sqlglot``) paired with ``join_proofs``, ``param_bindings``, ``cte_grains``, and ``outputs``.

Top-level ``resolution`` (``"resolved" | "unresolved"``) is orthogonal to validation ``status``
(``"draft" | "final"``). When ``resolution == "unresolved"``, ``transformation`` is forbidden and
``unresolved_reasons`` (one or more flexible natural-language statements) is required.
"""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue, StrictBool

from data_ontology_graph.model.entity_relationship import ReadingDirection
from data_ontology_graph.model.enums import EntityUniverse, MatchExistence, Multiplicity


Status = Literal["draft", "final"]
Resolution = Literal["resolved", "unresolved"]
LogicalRole = Literal["subject", "detail", "dimension", "filter", "bridge"]
DatasetRole = Literal["anchor", "detail", "dimension", "filter", "bridge"]
JoinProofKind = Literal["direct_edge", "conformed_identity", "polymorphic_guard", "domain_range"]
GapKind = Literal[
    "missing_link",
    "missing_concept",
    "polymorphic_link",
    "metadata_unknown",
    "domain_unknown",
    "ambiguous_requirement",
]


_LINK_ID_PATTERN = r"^L[1-9][0-9]{0,17}$"
_DEF_ID_PATTERN = r"^D[1-9][0-9]{0,17}$"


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


class LogicalLinkUsage(OpenModel):
    """Business-level reasoning (and optional condition-handling note) for one logical entity link."""

    note: str | None = None


class LogicalLink(OpenModel):
    """One certified business-layer entity link reading cited by `(entity_link_id, reading)`."""

    from_identity_id: str = Field(min_length=1)
    to_identity_id: str = Field(min_length=1)
    entity_link_id: str = Field(
        pattern=_LINK_ID_PATTERN, description="Snapshot-local entity link ID (`L<n>`)."
    )
    reading: ReadingDirection = Field(
        description="Reading direction of the cited entity link (`forward` or `reverse`)."
    )
    relation: str = Field(min_length=1, description="Stated verb phrase of the link.")
    reversed_relation: StrictBool = Field(
        description="True when this reading travels from object to subject of `relation`."
    )
    condition: str | None = Field(
        default=None,
        description="Optional business-term condition under which the link's claims hold.",
    )
    from_label: str | None = Field(
        default=None,
        description="Reading-oriented role label for `from_identity_id` (required on self pairs).",
    )
    to_label: str | None = Field(
        default=None,
        description="Reading-oriented role label for `to_identity_id` (required on self pairs).",
    )
    multiplicity: Multiplicity
    match_existence: MatchExistence
    reverse_match_existence: MatchExistence
    unknown_fields: list[str] | None = None
    realizing_node_ids: list[str] = Field(
        description="Selected `physical.datasets` node IDs realizing this link; empty `[]` if unmapped."
    )
    usage: LogicalLinkUsage | None = None


class LogicalLayer(OpenModel):
    """Business-term logical entities and their certified entity link readings."""

    entities: list[LogicalEntity]
    links: list[LogicalLink]


class Accessor(OpenModel):
    """The dataset's path of information, as the graph service returned it."""

    kind: str = Field(min_length=1)
    endpoint: str = Field(min_length=1)
    labels: dict[str, str] | None = None
    properties: dict[str, JsonValue] | None = None


class DatasetGrain(OpenModel):
    """A dataset's known row-key grain: required `columns` and optional/possibly-empty `description`."""

    columns: list[str] = Field(
        min_length=1,
        description="Non-empty row-key column names in ascending column-position order.",
    )
    description: str | None = Field(
        default=None,
        description="Optional row-boundary description (may be omitted or empty string).",
    )


class Column(OpenModel):
    """One catalog-grounded column selected for the objective (SQL usage belongs in Layer 3)."""

    id: str | None = Field(default=None, description="The column's snapshot-local ID (`C<n>`).")
    name: str = Field(min_length=1)
    description: str | None = Field(
        default=None,
        description="Catalog column description including encodings, codes, and sentinel values.",
    )
    note: str | None = None


class EntityDefinition(OpenModel):
    """One physical realization of a logical entity on a dataset (Phase 1/2 shape)."""

    id: str | None = Field(
        default=None, description="The entity definition's snapshot-local ID (`D<n>`)."
    )
    identity_id: str = Field(min_length=1)
    dataset_columns: list[str] = Field(
        min_length=1,
        description="Column names realizing the entity in ascending column-position order.",
    )
    expression: str | None = Field(
        default=None,
        description="Optional free-text expression, role, or transformation context.",
    )
    entity_universe: EntityUniverse | None = None
    unique: StrictBool | Literal["unknown"] | None = None
    total: StrictBool | Literal["unknown"] | None = None
    conforms: StrictBool | Literal["unknown"] | None = None
    unknown_fields: list[str] | None = None


class DatasetUsage(OpenModel):
    """Catalog-level role reasoning about one dataset."""

    role: DatasetRole | None = None
    note: str | None = None


class Dataset(OpenModel):
    """One realizing dataset record in Phase 1/2 shape with mandatory row-key grain (or `"unknown"`)."""

    node_id: str = Field(min_length=1)
    qualified_name: str = Field(min_length=1)
    description: str | None = None
    accessor: Accessor
    grain: DatasetGrain | Literal["unknown"] = Field(
        description="Row-key grain (`{columns, description?}`) or explicit `\"unknown\"`."
    )
    unknown_fields: list[str] | None = None
    columns: list[Column] | None = None
    entity_definitions: list[EntityDefinition] | None = None
    usage: DatasetUsage | None = None


class PivotDefinitionRef(OpenModel):
    """One endpoint entity definition of a stated pivot, hydrated in reading orientation."""

    id: str = Field(pattern=_DEF_ID_PATTERN, description="Snapshot-local entity definition ID (`D<n>`).")
    dataset_columns: list[str] = Field(
        min_length=1,
        description="Definition columns in ascending column-position order.",
    )


class PivotUsage(OpenModel):
    """Optional commentary (including condition-handling explanation) for one cited stated pivot."""

    note: str | None = None


class PhysicalPivot(OpenModel):
    """One stated pivot realization cited in reading orientation for a `logical.links` entry."""

    entity_link_id: str = Field(
        pattern=_LINK_ID_PATTERN, description="Snapshot-local entity link ID (`L<n>`) cited in `logical.links`."
    )
    reading: ReadingDirection = Field(
        description="Reading direction matching the cited `logical.links` entry (`forward` or `reverse`)."
    )
    node_id: str = Field(
        min_length=1, description="Dataset `node_id` in `physical.datasets` hosting this stated pivot."
    )
    from_definition: PivotDefinitionRef
    to_definition: PivotDefinitionRef
    usage: PivotUsage | None = None


class EdgeUsage(OpenModel):
    """Catalog/role disambiguation note for one directed edge (SQL join type & aggregation live in Layer 3)."""

    role: str | None = Field(
        default=None,
        description="Optional alias/role for role-played dimensions or self-joins (e.g. `from_fiscal_year`).",
    )
    note: str | None = None


class DirectedEdge(OpenModel):
    """One concrete directed relationship between two entity definitions of the same logical entity."""

    edge_id: str = Field(
        min_length=1,
        description="Canonical relationship ID (`D<i>-D<j>` in live graph sessions; local slug offline when `from_definition_id` is absent).",
    )
    identity_id: str = Field(min_length=1)
    from_node_id: str = Field(min_length=1)
    from_definition_id: str | None = Field(
        default=None,
        description="Snapshot-local ID (`D<n>`) of the start definition (required in live graph sessions).",
    )
    from_columns: list[str] = Field(
        min_length=1,
        description="Start definition columns in ascending column-position order.",
    )
    to_node_id: str = Field(min_length=1)
    to_definition_id: str | None = Field(
        default=None, description="Optional snapshot-local ID (`D<n>`) of the end definition."
    )
    to_columns: list[str] = Field(
        min_length=1,
        description="End definition columns in ascending column-position order.",
    )
    multiplicity: Multiplicity
    match_existence: MatchExistence
    reverse_multiplicity: Multiplicity
    reverse_match_existence: MatchExistence
    from_description: str | None = None
    to_description: str | None = None
    annotation: dict[str, JsonValue] | None = None
    usage: EdgeUsage | None = None


class PhysicalLayer(OpenModel):
    """Pure catalog-grounded datasets (with mandatory grain), optional stated pivots, and directed edges."""

    datasets: list[Dataset]
    edges: list[DirectedEdge]
    pivots: list[PhysicalPivot] = Field(
        default_factory=list,
        description="Optional stated pivot realizations hydrated in reading orientation.",
    )


class JoinProof(OpenModel):
    """Catalog-grounded justification for one JOIN inside `transformation.sql`."""

    cte: str = Field(min_length=1, description="CTE name (or `final`) containing this JOIN.")
    left: str = Field(min_length=1, description="Left table or CTE alias in the JOIN.")
    right: str = Field(min_length=1, description="Right table or CTE alias in the JOIN.")
    proof: JoinProofKind = Field(
        description=(
            "Closed proof tag: `direct_edge`, `conformed_identity`, `polymorphic_guard`, or `domain_range`."
        )
    )
    edge_id: str | None = Field(
        default=None,
        description="Required when `proof == 'direct_edge'`; must match a Layer-2 `physical.edges[].edge_id`.",
    )
    identity_id: str | None = Field(
        default=None,
        description="Required when `proof == 'conformed_identity'`; both joined datasets must define this entity in Layer 2.",
    )
    columns: list[str] | None = Field(
        default=None,
        description="Columns participating in the join/guard/range predicate.",
    )
    note: str | None = None


class ParamBinding(OpenModel):
    """Declaration for a `:param` bind placeholder used in `transformation.sql`."""

    param: str = Field(min_length=1, description="Parameter name (with or without leading `:`).")
    meaning: str = Field(min_length=1, description="Business meaning of the runtime or unbound domain value.")
    gap_id: str | None = Field(
        default=None,
        description="Top-level `gaps` key documenting a `domain_unknown` when column `description` lacks exact codes.",
    )


class CteGrain(OpenModel):
    """Row grain declaration for a CTE (or `final`) in `transformation.sql`."""

    cte: str = Field(min_length=1, description="CTE name or `final`.")
    keys: list[str] | Literal["unknown"] = Field(
        description="Row-identifying key columns (`[]` for 1-row scalar total, `\"unknown\"` when unverified)."
    )
    description: str | None = None


class TransformationOutput(OpenModel):
    """One named analytical output produced by `transformation.sql` (supports multi-grain objectives)."""

    name: str = Field(min_length=1)
    cte: str = Field(min_length=1, description="CTE name (or `final`) producing this output.")
    grain: list[str] | Literal["unknown"] = Field(
        description="Output row grain keys (`[]` for scalar total, `\"unknown\"` if unknown)."
    )
    description: str | None = None


class TransformationLayer(OpenModel):
    """Layer 3: proof-tagged dialect-neutral ANSI SQL CTEs closed strictly over Layers 1 & 2."""

    sql: str = Field(
        min_length=1,
        description=(
            "Dialect-neutral ANSI SQL query using WITH CTEs. Reference Layer-2 datasets by short "
            "table name or qualified_name, and represent unknown domain literals as `:param` placeholders."
        ),
    )
    join_proofs: list[JoinProof] = Field(
        default_factory=list,
        description="Catalog proof record for every JOIN in `sql` (except CROSS JOIN against scalar totals).",
    )
    param_bindings: list[ParamBinding] = Field(
        default_factory=list,
        description="Binding declaration for every `:param` placeholder in `sql`.",
    )
    cte_grains: list[CteGrain] = Field(
        default_factory=list,
        description="Explicit row grain on grain-establishing or grain-changing CTEs.",
    )
    outputs: list[TransformationOutput] = Field(
        min_length=1,
        description="One or more named analytical outputs (supports multi-grain questions).",
    )


def _logical_link_ref_schema(schema: dict[str, Any]) -> None:
    props = schema.get("properties")
    if isinstance(props, dict):
        if "entity_link_id" in props:
            props["entity_link_id"] = {
                "description": props["entity_link_id"]["description"],
                "pattern": _LINK_ID_PATTERN,
                "title": "Entity Link Id",
                "type": "string",
            }
        if "reading" in props:
            props["reading"] = {
                "description": props["reading"]["description"],
                "enum": ["forward", "reverse"],
                "title": "Reading",
                "type": "string",
            }
    schema["oneOf"] = [
        {"not": {"anyOf": [{"required": ["entity_link_id"]}, {"required": ["reading"]}]}},
        {"required": ["entity_link_id", "reading"]},
    ]


class LogicalLinkReference(OpenModel):
    """Reference to an entity pair (e.g. `missing_link`) or a specific `(entity_link_id, reading)` in a gap."""

    model_config = ConfigDict(extra="allow", json_schema_extra=_logical_link_ref_schema)

    from_identity_id: str = Field(min_length=1)
    to_identity_id: str = Field(min_length=1)
    entity_link_id: str | None = Field(
        default=None,
        pattern=_LINK_ID_PATTERN,
        description="Optional snapshot-local entity link ID (`L<n>`); must be paired with `reading`.",
    )
    reading: ReadingDirection | None = Field(
        default=None,
        description="Optional reading direction (`forward` or `reverse`); must be paired with `entity_link_id`.",
    )


class EdgeReference(OpenModel):
    from_definition_id: str | None = Field(
        default=None,
        description="Optional `id` (`D<n>`) of the entity definition the directed edge leaves.",
    )
    edge_id: str = Field(min_length=1)


class ColumnReference(OpenModel):
    node_id: str = Field(min_length=1)
    column: str = Field(min_length=1)
    role: str | None = Field(
        default=None,
        description="Optional edge `role` alias when referencing a role-played dimension dataset.",
    )


class Gap(OpenModel):
    """Knowledge the objective needs that the catalog cannot connect or supply."""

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
    """Three-layer Abstract Knowledge Graph (logical + physical + transformation) serving one analytical objective."""

    status: Status
    resolution: Resolution
    question: str = Field(min_length=1)
    objective: str | None = None
    graph: GraphInfo | None = None
    logical: LogicalLayer
    physical: PhysicalLayer
    transformation: TransformationLayer | None = None
    unresolved_reasons: list[str] | None = Field(
        default=None,
        description=(
            "Required (`minItems: 1`) when `resolution == 'unresolved'`. Flexible natural-language "
            "justifications citing supporting Layer 1/2 evidence, gaps, or blocking unknowns."
        ),
    )
    gaps: dict[str, Gap] | None = None
