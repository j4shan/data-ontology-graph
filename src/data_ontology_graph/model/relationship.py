from typing import ClassVar

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from data_ontology_graph.model.claims import ClaimModel
from data_ontology_graph.model.dataset import DefinitionKey, validate_column_set
from data_ontology_graph.model.enums import MatchExistence, Multiplicity


RELATIONSHIP_CLAIM_FIELDS: tuple[str, ...] = (
    "a_to_b.match_existence",
    "a_to_b.multiplicity",
    "b_to_a.match_existence",
    "b_to_a.multiplicity",
)
_SWAPPED_DIRECTION = {"a_to_b": "b_to_a", "b_to_a": "a_to_b"}


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class JoinEndpoint(StrictModel):
    node_id: str = Field(min_length=1)
    identity_id: str = Field(min_length=1)
    dataset_columns: list[str] = Field(min_length=1)

    @field_validator("dataset_columns")
    @classmethod
    def dataset_columns_must_be_valid_set(cls, value: list[str]) -> list[str]:
        return validate_column_set(value, label="dataset_columns")

    def identity_key(self) -> DefinitionKey:
        return DefinitionKey(self.node_id, self.identity_id, tuple(sorted(self.dataset_columns)))


class RelationshipDirection(StrictModel):
    multiplicity: Multiplicity
    match_existence: MatchExistence


class JoinRelationship(ClaimModel):
    """Derived relationship between two entity definitions of one logical entity.

    Precondition for same-dataset self-joins: callers must supply ``endpoint_a`` and
    ``endpoint_b`` in ascending ``MembershipIndex`` ordinal order (as ``MembershipIndex.pair``
    does), because canonical order on one dataset follows YAML ordinal order rather than column
    names (`system_design/functional.md#3.3.1`).
    """

    claim_fields: ClassVar[tuple[str, ...]] = RELATIONSHIP_CLAIM_FIELDS

    edge_id: str = Field(min_length=1)
    endpoint_a: JoinEndpoint
    endpoint_b: JoinEndpoint
    a_to_b: RelationshipDirection
    b_to_a: RelationshipDirection

    @model_validator(mode="after")
    def canonicalize(self) -> "JoinRelationship":
        original_a = self.endpoint_a.identity_key()
        left, right = canonical_endpoints(self.endpoint_a, self.endpoint_b)
        if left.identity_key() != original_a:
            self.a_to_b, self.b_to_a = self.b_to_a, self.a_to_b
        self.endpoint_a = left
        self.endpoint_b = right
        return self

    def unknown_fields_from(self, node_id: str) -> list[str]:
        """Unknown direction fields relative to a traversal that starts at ``node_id``."""
        if self.endpoint_a.node_id == node_id:
            outgoing = "a_to_b"
        elif self.endpoint_b.node_id == node_id:
            outgoing = "b_to_a"
        else:
            raise KeyError(node_id)
        relative = {outgoing: "direction", _SWAPPED_DIRECTION[outgoing]: "reverse_direction"}
        return sorted(
            f"{relative[direction]}.{field}"
            for direction, field in (path.split(".", 1) for path in self.unknown_fields())
        )


class JoinAnnotation(StrictModel):
    edge_id: str
    description: str = ""
    tags: list[str] = Field(default_factory=list)


def canonical_endpoints(
    endpoint_a: JoinEndpoint, endpoint_b: JoinEndpoint
) -> tuple[JoinEndpoint, JoinEndpoint]:
    """Order cross-dataset endpoints by ascending node_id; preserve same-dataset ordinal order."""
    if endpoint_a.node_id <= endpoint_b.node_id:
        return endpoint_a, endpoint_b
    return endpoint_b, endpoint_a
