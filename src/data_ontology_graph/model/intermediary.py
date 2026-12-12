from typing import Annotated, ClassVar, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator
from pydantic_core import InitErrorDetails, PydanticCustomError

from data_ontology_graph.model.claims import ClaimModel
from data_ontology_graph.model.dataset import (
    COLUMNS_DESCRIPTION,
    CONFORMS_DESCRIPTION,
    DATASET_COLUMNS_DESCRIPTION,
    ENTITY_DEFINITIONS_DESCRIPTION,
    ENTITY_UNIVERSE_DESCRIPTION,
    EXPRESSION_DESCRIPTION,
    GRAIN_DESCRIPTION,
    IDENTITY_ID_DESCRIPTION,
    NODE_DESCRIPTION,
    NODE_ID_DESCRIPTION,
    QUALIFIED_NAME_DESCRIPTION,
    TOTAL_DESCRIPTION,
    UNIQUE_DESCRIPTION,
    ColumnMetadata,
    DatasetAccessor,
    DatasetGrain,
    DatasetNode,
    EntityDefinition,
    duplicate_accessor_entries,
    validate_node_invariants,
)
from data_ontology_graph.model.entity_relationship import (
    EntityRelationship,
    duplicate_pair_errors,
    pivot_reference_errors,
)
from data_ontology_graph.model.enums import EntityUniverse, Unknown


class LogicalIdentity(BaseModel):
    model_config = ConfigDict(extra="forbid")

    identity_id: str = Field(min_length=1, pattern=r"\S")
    name: str = Field(min_length=1, pattern=r"\S")
    description: str = ""
    synonyms: list[str] = Field(default_factory=list)


class LogicalIdentityDefinition(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, pattern=r"\S")
    description: str = ""
    synonyms: list[str] = Field(default_factory=list)


class IntermediaryDirectoryManifest(BaseModel):
    """Inventory of collection-owned files for one finalized YAML directory."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["1"] = Field(
        description="Schema version shared by the manifest and every collection file."
    )
    logical_identities: str = Field(
        title="Logical Entities",
        min_length=1,
        description="Relative path of the only logical-entities collection file (`logical_identities`).",
    )
    entity_relationships: str | None = Field(
        default=None,
        title="Cross-Entity Relationships",
        min_length=1,
        description=(
            "Relative path of the only cross-entity relationship collection file "
            "(`entity_relationships`); absent means there are none."
        ),
    )
    nodes: list[Annotated[str, Field(min_length=1)]] = Field(
        min_length=1,
        description="Relative paths of the files that partition the nodes collection.",
        json_schema_extra={"uniqueItems": True},
    )

    @field_validator("logical_identities", "entity_relationships")
    @classmethod
    def scalar_paths_must_be_nonblank(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("collection path must not be blank")
        return value

    @field_validator("nodes")
    @classmethod
    def node_paths_must_be_nonblank_and_unique(cls, value: list[str]) -> list[str]:
        if any(not path.strip() for path in value):
            raise ValueError("collection path must not be blank")
        if len(value) != len(set(value)):
            raise ValueError("node collection paths must be unique")
        return value

    @model_validator(mode="after")
    def collection_paths_must_be_unique(self) -> "IntermediaryDirectoryManifest":
        paths = [self.logical_identities, *self.nodes]
        if self.entity_relationships is not None:
            paths.append(self.entity_relationships)
        if len(paths) != len(set(paths)):
            raise ValueError("each collection path must appear exactly once")
        return self


class IntermediaryEntityDefinition(ClaimModel):
    claim_fields: ClassVar[tuple[str, ...]] = EntityDefinition.claim_fields

    identity_id: str = Field(min_length=1, description=IDENTITY_ID_DESCRIPTION)
    dataset_columns: list[str] = Field(min_length=1, description=DATASET_COLUMNS_DESCRIPTION)
    expression: str | None = Field(default=None, pattern=r"\S", description=EXPRESSION_DESCRIPTION)
    entity_universe: EntityUniverse = Field(description=ENTITY_UNIVERSE_DESCRIPTION)
    unique: bool | Unknown = Field(description=UNIQUE_DESCRIPTION)
    total: bool | Unknown = Field(description=TOTAL_DESCRIPTION)
    conforms: bool | Unknown = Field(description=CONFORMS_DESCRIPTION)

    @field_validator("dataset_columns")
    @classmethod
    def dataset_columns_must_be_valid_set(cls, value: list[str]) -> list[str]:
        return EntityDefinition.dataset_columns_must_be_valid_set(value)

    @field_validator("identity_id")
    @classmethod
    def identity_id_must_be_nonempty(cls, value: str) -> str:
        return EntityDefinition.identity_id_must_be_nonempty(value)

    @model_validator(mode="after")
    def complete_must_conform(self) -> "IntermediaryEntityDefinition":
        EntityDefinition.complete_must_conform(self)
        return self

    def to_runtime(self) -> EntityDefinition:
        return EntityDefinition.model_validate(self.model_dump())


class IntermediaryNode(ClaimModel):
    claim_fields: ClassVar[tuple[str, ...]] = DatasetNode.claim_fields

    node_id: str = Field(min_length=1, pattern=r"\S", description=NODE_ID_DESCRIPTION)
    qualified_name: str = Field(min_length=1, pattern=r"\S", description=QUALIFIED_NAME_DESCRIPTION)
    description: str = Field(default="", description=NODE_DESCRIPTION)
    accessor: DatasetAccessor
    grain: DatasetGrain | Unknown = Field(description=GRAIN_DESCRIPTION)
    columns: list[ColumnMetadata] = Field(min_length=1, description=COLUMNS_DESCRIPTION)
    entity_definitions: list[IntermediaryEntityDefinition] = Field(
        default_factory=list, description=ENTITY_DEFINITIONS_DESCRIPTION
    )

    @model_validator(mode="after")
    def validate_intermediary_properties(self) -> "IntermediaryNode":
        validate_node_invariants(self.columns, self.entity_definitions, self.grain)
        return self

    def to_runtime(self) -> DatasetNode:
        return DatasetNode(
            node_id=self.node_id,
            qualified_name=self.qualified_name,
            description=self.description,
            accessor=self.accessor,
            grain=self.grain,
            columns=self.columns,
            entity_definitions=[definition.to_runtime() for definition in self.entity_definitions],
        )


class IntermediaryDefinition(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["1"]
    logical_identities: dict[str, LogicalIdentityDefinition] = Field(
        min_length=1, title="Logical Entities"
    )
    nodes: list[IntermediaryNode] = Field(min_length=1)
    entity_relationships: list[EntityRelationship] = Field(
        default_factory=list,
        title="Cross-Entity Relationships",
        description="Cross-entity relationships between registered logical entities.",
    )

    @model_validator(mode="after")
    def validate_registry_and_references(self) -> "IntermediaryDefinition":
        errors: list[InitErrorDetails] = []
        for key in self.logical_identities:
            if not key.strip():
                errors.append(
                    InitErrorDetails(
                        type=PydanticCustomError(
                            "blank_identity_id",
                            "logical entity registry keys must not be blank",
                        ),
                        loc=("logical_identities", key),
                        input=key,
                    )
                )

        seen_nodes: set[str] = set()
        for node_idx, node in enumerate(self.nodes):
            if node.node_id in seen_nodes:
                errors.append(
                    InitErrorDetails(
                        type=PydanticCustomError(
                            "duplicate_node_id",
                            f"node_id values must be unique: {node.node_id!r}",
                        ),
                        loc=("nodes", node_idx, "node_id"),
                        input=node.node_id,
                    )
                )
            seen_nodes.add(node.node_id)

        for node_idx, message in duplicate_accessor_entries(self.nodes):
            errors.append(
                InitErrorDetails(
                    type=PydanticCustomError("duplicate_accessor", message),
                    loc=("nodes", node_idx, "accessor"),
                    input=self.nodes[node_idx].accessor.model_dump(mode="json"),
                )
            )

        known_identities = set(self.logical_identities)
        for node_idx, node in enumerate(self.nodes):
            for def_idx, definition in enumerate(node.entity_definitions):
                if definition.identity_id not in known_identities:
                    errors.append(
                        InitErrorDetails(
                            type=PydanticCustomError(
                                "unknown_logical_entity",
                                f"node {node.node_id!r} references unknown logical entity "
                                f"{definition.identity_id!r}",
                            ),
                            loc=("nodes", node_idx, "entity_definitions", def_idx, "identity_id"),
                            input=definition.identity_id,
                        )
                    )

        for rel_idx, relationship in enumerate(self.entity_relationships):
            unknown = sorted(set(relationship.endpoints) - known_identities)
            if unknown:
                errors.append(
                    InitErrorDetails(
                        type=PydanticCustomError(
                            "unknown_logical_entity",
                            f"cross-entity relationship {list(relationship.endpoints)} references "
                            f"unknown logical entities {unknown}",
                        ),
                        loc=("entity_relationships", rel_idx, "endpoints"),
                        input=list(relationship.endpoints),
                    )
                )

        errors.extend(duplicate_pair_errors(self.entity_relationships))
        errors.extend(
            pivot_reference_errors(
                self.entity_relationships,
                {node.node_id: node for node in self.nodes},
            )
        )
        if errors:
            raise ValidationError.from_exception_data(self.__class__.__name__, errors)
        return self

    def runtime_entity_relationships(self) -> list[EntityRelationship]:
        """Preserve YAML document order so ``L<n>`` ordinals match document order."""
        return [relationship.model_copy(deep=True) for relationship in self.entity_relationships]

    def runtime_identities(self) -> list[LogicalIdentity]:
        return [
            LogicalIdentity(identity_id=identity_id, **definition.model_dump())
            for identity_id, definition in sorted(self.logical_identities.items())
        ]
