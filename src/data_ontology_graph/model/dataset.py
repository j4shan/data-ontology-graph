import json
from collections.abc import Iterable, Mapping, Sequence
from typing import Annotated, ClassVar, NamedTuple, Protocol

from pydantic import BaseModel, ConfigDict, Field, JsonValue, PrivateAttr, field_validator, model_validator

from data_ontology_graph.model.claims import ClaimModel
from data_ontology_graph.model.enums import EntityUniverse, Unknown


MAX_COLUMNS_PER_NODE = 65_535
"""Column positions within one dataset node use 16-bit unsigned integers."""

ACCESSOR_SOFT_LIMIT = 256
"""Characters of an accessor's canonical JSON above which the build warns (graph-model 2.8)."""

_POSITION_TUPLE_CACHE: dict[tuple[int, ...], tuple[int, ...]] = {}

# Shared field descriptions used by both the intermediary schema models and runtime dataset models.
NODE_ID_DESCRIPTION = (
    "Stable dataset identity chosen by the contributor and unique in the graph. It "
    "does not depend on accessor content; keep it while the accessor leads to the "
    "same data."
)
QUALIFIED_NAME_DESCRIPTION = "Fully qualified deployed name of the dataset, used to write and check SQL."
NODE_DESCRIPTION = "What a row represents and how the dataset was built, such as SCD Type 2."
GRAIN_DESCRIPTION = "The dataset's row key (columns and optional description), or explicit unknown."
GRAIN_COLUMNS_DESCRIPTION = (
    "Non-empty, duplicate-free set of physical columns forming the dataset's row key. "
    "Every grain column is non-null in every record, and no two records share one combination."
)
GRAIN_TEXT_DESCRIPTION = "Optional free-text description of what one record represents."
COLUMNS_DESCRIPTION = "Ordered list of physical columns declared on the dataset."
ENTITY_DEFINITIONS_DESCRIPTION = "Physical realizations of registered logical entities on this dataset."
COLUMN_NAME_DESCRIPTION = "Node-local physical column name."
COLUMN_DESCRIPTION = (
    "What the column holds, including encodings, codes, and sentinel values."
)
IDENTITY_ID_DESCRIPTION = "Registered logical entity ID realized by this entity definition."
DATASET_COLUMNS_DESCRIPTION = (
    "Complete, non-empty, duplicate-free set of node-local physical columns realizing the entity; "
    "the order written in YAML carries no meaning."
)
EXPRESSION_DESCRIPTION = (
    "Optional non-blank free text describing how this definition realizes the logical entity, "
    "such as a transformation, dialect context, or role."
)
ENTITY_UNIVERSE_DESCRIPTION = (
    "Whether the definition's key values cover the logical entity's complete population "
    "(complete), part of it (partial), or are unassessed (unknown)."
)
UNIQUE_DESCRIPTION = (
    "Whether an instance of the logical entity appears in at most one record of the dataset. "
    "Records with a null key hold no instance."
)
TOTAL_DESCRIPTION = "Whether every record has a non-null key."
CONFORMS_DESCRIPTION = (
    "Whether every non-null key value belongs to the logical entity's population, with no "
    "orphan values. A complete definition conforms by definition."
)


class DefinitionKey(NamedTuple):
    """Identifies one entity definition: its dataset, logical entity ID, and columns."""

    node_id: str
    identity_id: str
    dataset_columns: tuple[str, ...]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class DatasetAccessor(StrictModel):
    """A credential-free path of information to a dataset's data (`product/graph-model.md#2.6`).

    The graph never follows, resolves, or interprets an accessor. Keys and values of ``labels``
    and ``properties`` are the contributor's choice.
    """

    kind: str = Field(
        pattern=r"\S",
        description="Free-text name of the kind of system the endpoint belongs to.",
    )
    endpoint: str = Field(
        pattern=r"\S",
        description=(
            "Where the path of information starts, in any form: an address, URI, account "
            "identifier, connector-plugin connection name, or shared document."
        ),
    )
    labels: dict[Annotated[str, Field(min_length=1)], str] = Field(default_factory=dict)
    properties: dict[str, JsonValue] | None = Field(default=None, min_length=1)

    def canonical_json(self) -> str:
        """The accessor as written, without absent optional fields, in canonical JSON."""
        return json.dumps(
            self.model_dump(mode="json", exclude_defaults=True),
            ensure_ascii=False, separators=(",", ":"), sort_keys=True,
        )

    def identity(self) -> tuple[str, str, str]:
        """What makes two accessors the same access location; labels are not compared."""
        return (
            self.kind,
            self.endpoint,
            json.dumps(self.properties, separators=(",", ":"), sort_keys=True),
        )


class _HasAccessor(Protocol):
    node_id: str
    accessor: DatasetAccessor


def duplicate_accessor_entries(nodes: Iterable[_HasAccessor]) -> list[tuple[int, str]]:
    """One ``(node_index, message)`` per dataset whose accessor equals an earlier dataset's (2.7)."""
    owners: dict[tuple[str, str, str], str] = {}
    entries: list[tuple[int, str]] = []
    for index, node in enumerate(nodes):
        key = node.accessor.identity()
        if key in owners:
            entries.append((
                index,
                f"datasets {owners[key]!r} and {node.node_id!r} have the same accessor "
                "kind, endpoint, and properties",
            ))
        else:
            owners[key] = node.node_id
    return entries


def duplicate_accessor_messages(nodes: Iterable[_HasAccessor]) -> list[str]:
    """One message per dataset whose accessor equals an earlier dataset's (graph-model 2.7)."""
    return [message for _, message in duplicate_accessor_entries(nodes)]


def validate_column_set(value: list[str], *, label: str = "dataset_columns") -> list[str]:
    """Validate a non-empty, duplicate-free set of non-blank column names (unordered in YAML)."""
    if any(not column.strip() for column in value):
        raise ValueError(f"{label} must not contain blank names")
    if len(value) != len(set(value)):
        raise ValueError(f"{label} must not contain duplicate columns")
    return value


def intern_positions(positions: Iterable[int]) -> tuple[int, ...]:
    """Return a shared, sorted ascending tuple of 0-based column positions."""
    key = tuple(sorted(positions))
    cached = _POSITION_TUPLE_CACHE.get(key)
    if cached is None:
        _POSITION_TUPLE_CACHE[key] = key
        return key
    return cached


def is_sorted_subset(subset: Sequence[int], superset: Sequence[int]) -> bool:
    """Return whether every element of sorted ``subset`` appears in sorted ``superset``."""
    i = 0
    j = 0
    n_sub = len(subset)
    n_sup = len(superset)
    while i < n_sub and j < n_sup:
        if subset[i] == superset[j]:
            i += 1
            j += 1
        elif subset[i] > superset[j]:
            j += 1
        else:
            return False
    return i == n_sub


class ColumnMetadata(StrictModel):
    name: str = Field(min_length=1, pattern=r"\S", description=COLUMN_NAME_DESCRIPTION)
    description: str = Field(default="", description=COLUMN_DESCRIPTION)


class DatasetGrain(StrictModel):
    columns: list[str] = Field(min_length=1, description=GRAIN_COLUMNS_DESCRIPTION)
    description: str = Field(default="", description=GRAIN_TEXT_DESCRIPTION)

    @field_validator("columns")
    @classmethod
    def columns_must_be_nonempty_and_unique(cls, value: list[str]) -> list[str]:
        return validate_column_set(value, label="grain columns")


class EntityDefinition(ClaimModel):
    claim_fields: ClassVar[tuple[str, ...]] = ("conforms", "entity_universe", "total", "unique")

    identity_id: str = Field(min_length=1, description=IDENTITY_ID_DESCRIPTION)
    dataset_columns: list[str] = Field(min_length=1, description=DATASET_COLUMNS_DESCRIPTION)
    expression: str | None = Field(default=None, pattern=r"\S", description=EXPRESSION_DESCRIPTION)
    entity_universe: EntityUniverse = Field(description=ENTITY_UNIVERSE_DESCRIPTION)
    unique: bool | Unknown = Field(description=UNIQUE_DESCRIPTION)
    total: bool | Unknown = Field(description=TOTAL_DESCRIPTION)
    conforms: bool | Unknown = Field(description=CONFORMS_DESCRIPTION)

    @field_validator("identity_id")
    @classmethod
    def identity_id_must_be_nonempty(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("identity_id must not be empty")
        return value

    @field_validator("dataset_columns")
    @classmethod
    def dataset_columns_must_be_valid_set(cls, value: list[str]) -> list[str]:
        return validate_column_set(value, label="dataset_columns")

    @model_validator(mode="after")
    def complete_must_conform(self) -> "EntityDefinition":
        if self.entity_universe == EntityUniverse.COMPLETE and self.conforms is False:
            raise ValueError("a complete entity definition conforms by definition")
        return self

    def key(self, node_id: str) -> DefinitionKey:
        return DefinitionKey(node_id, self.identity_id, tuple(sorted(self.dataset_columns)))

    def conforming(self) -> bool | None:
        """Whether every non-null key value belongs to the population; None when unknown."""
        if self.entity_universe == EntityUniverse.COMPLETE or self.conforms is True:
            return True
        return False if self.conforms is False else None

    def role_description(self, columns: Sequence[ColumnMetadata] | Mapping[str, str]) -> str | None:
        """Descriptive text for this definition: its expression, else its single column's description (1.9)."""
        if self.expression is not None:
            return self.expression
        if len(self.dataset_columns) != 1:
            return None
        col_name = self.dataset_columns[0]
        if isinstance(columns, Mapping):
            text = columns.get(col_name, "")
        else:
            text = next((col.description for col in columns if col.name == col_name), "")
        return text if text.strip() else None


class _DefinitionLike(Protocol):
    identity_id: str
    dataset_columns: list[str]


def validate_node_invariants(
    columns: Sequence[ColumnMetadata],
    entity_definitions: Sequence[_DefinitionLike],
    grain: DatasetGrain | Unknown,
) -> tuple[dict[str, int], tuple[int, ...] | None, tuple[tuple[int, ...], ...]]:
    """Shared node invariant checks for both intermediary and runtime dataset nodes.

    Returns ``(column_positions, grain_positions, definition_positions)``.
    """
    if len(columns) > MAX_COLUMNS_PER_NODE:
        raise ValueError(f"a dataset may have at most {MAX_COLUMNS_PER_NODE} columns")
    positions: dict[str, int] = {}
    for pos, column in enumerate(columns):
        if column.name in positions:
            raise ValueError("column names within a dataset must be unique")
        positions[column.name] = pos

    seen_definitions: set[tuple[str, tuple[int, ...]]] = set()
    def_positions: list[tuple[int, ...]] = []
    for definition in entity_definitions:
        missing = [col for col in definition.dataset_columns if col not in positions]
        if missing:
            raise ValueError(
                f"entity definition {definition.identity_id!r} uses missing columns: {missing}"
            )
        col_pos = intern_positions(positions[col] for col in definition.dataset_columns)
        key = (definition.identity_id, col_pos)
        if key in seen_definitions:
            raise ValueError(
                "entity definitions must be unique by identity_id and dataset_columns"
            )
        seen_definitions.add(key)
        def_positions.append(col_pos)

    grain_pos: tuple[int, ...] | None = None
    if isinstance(grain, DatasetGrain):
        missing = [col for col in grain.columns if col not in positions]
        if missing:
            raise ValueError(f"grain uses missing columns: {missing}")
        grain_pos = intern_positions(positions[col] for col in grain.columns)

    return positions, grain_pos, tuple(def_positions)


class DatasetNode(ClaimModel):
    claim_fields: ClassVar[tuple[str, ...]] = ("grain",)

    node_id: str = Field(min_length=1, pattern=r"\S", description=NODE_ID_DESCRIPTION)
    qualified_name: str = Field(min_length=1, pattern=r"\S", description=QUALIFIED_NAME_DESCRIPTION)
    description: str = Field(default="", description=NODE_DESCRIPTION)
    accessor: DatasetAccessor
    grain: DatasetGrain | Unknown = Field(description=GRAIN_DESCRIPTION)
    columns: list[ColumnMetadata] = Field(min_length=1, description=COLUMNS_DESCRIPTION)
    entity_definitions: list[EntityDefinition] = Field(
        default_factory=list, description=ENTITY_DEFINITIONS_DESCRIPTION
    )

    _column_positions: dict[str, int] = PrivateAttr(default_factory=dict)
    _grain_positions: tuple[int, ...] | None = PrivateAttr(default=None)
    _definition_column_positions: tuple[tuple[int, ...], ...] = PrivateAttr(default=())

    def column_position(self, name: str) -> int:
        """0-based YAML column position within this dataset node."""
        return self._column_positions[name]

    def grain_column_positions(self) -> tuple[int, ...] | None:
        """Interned sorted ascending tuple of column positions for the grain, or None when unknown."""
        return self._grain_positions

    def grain_column_names(self) -> list[str] | None:
        """Grain column names in ascending column-position order, or None when unknown."""
        if self._grain_positions is None:
            return None
        return [self.columns[pos].name for pos in self._grain_positions]

    def definition_column_positions(self, index: int) -> tuple[int, ...]:
        """Interned sorted ascending tuple of column positions for ``entity_definitions[index]``."""
        return self._definition_column_positions[index]

    def grain_entity_definitions(self) -> list[EntityDefinition]:
        """Entity definitions whose ``dataset_columns`` all lie within the grain (graph-model 2.4)."""
        if self._grain_positions is None:
            return []
        return [
            definition
            for definition, positions in zip(self.entity_definitions, self._definition_column_positions)
            if is_sorted_subset(positions, self._grain_positions)
        ]

    @model_validator(mode="after")
    def validate_invariants(self) -> "DatasetNode":
        positions, grain_pos, def_pos = validate_node_invariants(
            self.columns, self.entity_definitions, self.grain
        )
        self._column_positions = positions
        self._grain_positions = grain_pos
        self._definition_column_positions = def_pos
        return self
