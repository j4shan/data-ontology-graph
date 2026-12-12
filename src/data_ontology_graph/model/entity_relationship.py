"""Cross-entity relationships and certified, conditional entity links (`product/graph-model.md#3.9-3.21`).

A cross-entity relationship names an unordered pair of registered logical entities and lists one
or more certified entity links. Each entity link states one way the two entities relate, with its
own relation phrase, optional condition, claims, optional endpoint role labels (required for a self
pair), and optional reviewed pivots on datasets.

At build/load time, logical entities receive internal snapshot-local integer ``entity_id``s (1..n
in ascending ``identity_id`` order) and entity links receive snapshot-local ``entity_link_id``s
(``L1..Ln`` in YAML document order). Claims are normalized to endpoint order and stored in a
single immutable tuple of slotted ``NormalizedEntityLink`` records with one nested adjacency map
(``entity_id -> partner_entity_id -> (start, stop)`` ordinal range) and definition-ordinal pivots.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Annotated, Any, ClassVar, Literal, Protocol

from pydantic import Field, ValidationError, field_validator, model_validator
from pydantic_core import InitErrorDetails, PydanticCustomError

from data_ontology_graph.model import ids
from data_ontology_graph.model.claims import ClaimModel, is_unknown
from data_ontology_graph.model.dataset import (
    DefinitionKey,
    StrictModel,
    validate_column_set,
)
from data_ontology_graph.model.enums import MatchExistence, Multiplicity

if TYPE_CHECKING:
    from data_ontology_graph.model.derivation import MembershipIndex
    from data_ontology_graph.model.intermediary import LogicalIdentity


ReadingDirection = Literal["forward", "reverse"]

_VALID_MULTIPLICITIES = frozenset(m.value for m in Multiplicity)
_VALID_MATCH_EXISTENCES = frozenset(m.value for m in MatchExistence)


def collapse_whitespace(text: str) -> str:
    """Trim and collapse internal whitespace runs while preserving case."""
    return " ".join(text.split())


def _format_dedup_key(key: tuple[str, bool, str | None]) -> str:
    relation, reverse, condition = key
    cond_part = "<none>" if condition is None else repr(condition)
    return f"relation={relation!r}, reverse={str(reverse).lower()}, condition={cond_part}"


class EntityLinkPivot(StrictModel):
    """A stated, reviewed realization of an entity link on one dataset (`product/graph-model.md#3.20`)."""

    node_id: str = Field(
        min_length=1,
        pattern=r"\S",
        description="Dataset node_id that realizes both endpoints of the entity link.",
    )
    definitions: tuple[
        Annotated[list[str], Field(min_length=1)],
        Annotated[list[str], Field(min_length=1)],
    ] = Field(
        description=(
            "The two entity definitions on node_id, in endpoint order, each identified by its "
            "dataset_columns set."
        ),
    )

    @field_validator("definitions")
    @classmethod
    def definitions_must_be_valid_column_sets(
        cls, value: tuple[list[str], list[str]]
    ) -> tuple[list[str], list[str]]:
        left = validate_column_set(value[0], label="pivot definitions[0]")
        right = validate_column_set(value[1], label="pivot definitions[1]")
        return (left, right)

    def identity_key(self) -> tuple[str, frozenset[str], frozenset[str]]:
        return (self.node_id, frozenset(self.definitions[0]), frozenset(self.definitions[1]))


class EntityLink(ClaimModel):
    """One certified statement of how two logical entities relate (`product/graph-model.md#3.11-3.20`)."""

    claim_fields: ClassVar[tuple[str, ...]] = (
        "multiplicity",
        "match_existence.0",
        "match_existence.1",
    )

    relation: str = Field(
        pattern=r"\S",
        description=(
            "Non-blank verb phrase with an action verb, read from subject to object. "
            "States no quantity; cardinality belongs only in multiplicity and match_existence."
        ),
    )
    reverse: bool = Field(
        default=False,
        description=(
            "Selects the subject of the relation: false (default) makes endpoints[0] the subject; "
            "true makes endpoints[1] the subject. Not allowed on a self pair."
        ),
    )
    condition: str | None = Field(
        default=None,
        pattern=r"\S",
        description=(
            "Optional non-blank business clause read after 'when' stating when the link's claims "
            "hold. Absent means the claims hold unconditionally."
        ),
    )
    multiplicity: Multiplicity = Field(
        description="Multiplicity read from subject to object; unknown allowed.",
    )
    match_existence: tuple[MatchExistence, MatchExistence] = Field(
        description=(
            "Two match-existence values, [subject, object], applying when the link's condition "
            "holds; unknown allowed."
        ),
    )
    labels: (
        tuple[Annotated[str, Field(pattern=r"\S")], Annotated[str, Field(pattern=r"\S")]] | None
    ) = Field(
        default=None,
        description=(
            "Two short non-blank role labels in endpoint order. Required and must be distinct on "
            "a self pair; optional when endpoints differ."
        ),
    )
    pivots: list[EntityLinkPivot] = Field(
        default_factory=list,
        description=(
            "Optional stated, reviewed dataset realizations of this link, with definitions in "
            "endpoint order."
        ),
    )

    @field_validator("pivots")
    @classmethod
    def pivots_must_be_distinct(cls, value: list[EntityLinkPivot]) -> list[EntityLinkPivot]:
        seen: set[tuple[str, frozenset[str], frozenset[str]]] = set()
        for pivot in value:
            key = pivot.identity_key()
            if key in seen:
                raise ValueError(
                    f"duplicate pivot on dataset {pivot.node_id!r} with definitions "
                    f"{[sorted(key[1]), sorted(key[2])]!r}"
                )
            seen.add(key)
        return value

    def dedup_key(self) -> tuple[str, bool, str | None]:
        """Normalization key for duplicate detection within one pair (whitespace-collapsed, case-kept)."""
        return (
            collapse_whitespace(self.relation),
            self.reverse,
            None if self.condition is None else collapse_whitespace(self.condition),
        )

    def endpoint_order_claims(self) -> tuple[Multiplicity, MatchExistence, MatchExistence]:
        """Claims normalized to endpoint order (endpoints[0] -> endpoints[1])."""
        first, second = self.match_existence
        if self.reverse:
            return (self.multiplicity.mirrored(), second, first)
        return (self.multiplicity, first, second)


class EntityRelationship(StrictModel):
    """Cross-entity relationship for one unordered pair of logical entities (`product/graph-model.md#3.9-3.10`)."""

    endpoints: tuple[Annotated[str, Field(min_length=1)], Annotated[str, Field(min_length=1)]] = (
        Field(
            description=(
                "The unordered pair of logical entity IDs, in ascending lexical order. Both may "
                "name the same logical entity."
            ),
        )
    )
    links: list[EntityLink] = Field(
        min_length=1,
        description="Non-empty list of certified entity links for this endpoint pair.",
    )

    @field_validator("endpoints")
    @classmethod
    def endpoints_must_be_ordered(cls, value: tuple[str, str]) -> tuple[str, str]:
        if any(not endpoint.strip() for endpoint in value):
            raise ValueError("endpoints must not be blank")
        if value[0] > value[1]:
            raise ValueError("endpoints must be in ascending lexical order")
        return value

    @model_validator(mode="after")
    def validate_links(self) -> "EntityRelationship":
        is_self = self.endpoints[0] == self.endpoints[1]
        positions_by_key: dict[tuple[str, bool, str | None], list[int]] = {}
        errors: list[InitErrorDetails] = []
        for index, link in enumerate(self.links):
            if is_self:
                if link.reverse or "reverse" in link.model_fields_set:
                    errors.append(
                        InitErrorDetails(
                            type=PydanticCustomError(
                                "self_pair_reverse",
                                f"reverse is not allowed on self pair {list(self.endpoints)}",
                            ),
                            loc=("links", index, "reverse"),
                            input=link.reverse,
                        )
                    )
                if link.labels is None:
                    errors.append(
                        InitErrorDetails(
                            type=PydanticCustomError(
                                "self_pair_labels",
                                f"self pair {list(self.endpoints)} requires two distinct non-blank labels",
                            ),
                            loc=("links", index, "labels"),
                            input=link.labels,
                        )
                    )
                elif collapse_whitespace(link.labels[0]) == collapse_whitespace(link.labels[1]):
                    errors.append(
                        InitErrorDetails(
                            type=PydanticCustomError(
                                "self_pair_labels",
                                f"self pair {list(self.endpoints)} labels must be distinct",
                            ),
                            loc=("links", index, "labels"),
                            input=list(link.labels),
                        )
                    )
                for pivot_index, pivot in enumerate(link.pivots):
                    if frozenset(pivot.definitions[0]) == frozenset(pivot.definitions[1]):
                        errors.append(
                            InitErrorDetails(
                                type=PydanticCustomError(
                                    "self_pair_pivot",
                                    f"self pair pivot definitions on {pivot.node_id!r} must differ",
                                ),
                                loc=("links", index, "pivots", pivot_index, "definitions"),
                                input=pivot.definitions,
                            )
                        )
            positions_by_key.setdefault(link.dedup_key(), []).append(index)

        for key, positions in positions_by_key.items():
            if len(positions) > 1:
                locs = ", ".join(f"links[{pos}]" for pos in positions)
                errors.append(
                    InitErrorDetails(
                        type=PydanticCustomError(
                            "duplicate_entity_link",
                            f"duplicate entity link in pair {list(self.endpoints)} for "
                            f"{_format_dedup_key(key)} at {locs}",
                        ),
                        loc=("links",),
                        input=positions,
                    )
                )

        if errors:
            raise ValidationError.from_exception_data(self.__class__.__name__, errors)
        return self


class _DefinitionLike(Protocol):
    identity_id: str
    dataset_columns: list[str]


class _NodeLike(Protocol):
    node_id: str
    entity_definitions: Sequence[_DefinitionLike]


def duplicate_pair_errors(relationships: Sequence[EntityRelationship]) -> list[InitErrorDetails]:
    """One located error per endpoint pair listed more than once."""
    seen: set[tuple[str, str]] = set()
    errors: list[InitErrorDetails] = []
    for index, relationship in enumerate(relationships):
        if relationship.endpoints in seen:
            errors.append(
                InitErrorDetails(
                    type=PydanticCustomError(
                        "duplicate_pair",
                        f"cross-entity relationship {list(relationship.endpoints)} is listed more than once",
                    ),
                    loc=("entity_relationships", index, "endpoints"),
                    input=list(relationship.endpoints),
                )
            )
        seen.add(relationship.endpoints)
    return errors


def pivot_reference_errors(
    relationships: Sequence[EntityRelationship],
    nodes_by_id: Mapping[str, _NodeLike],
) -> list[InitErrorDetails]:
    """Located errors for every link pivot referencing an unknown dataset or definition."""
    definitions_by_node: dict[str, set[tuple[str, frozenset[str]]]] = {
        node_id: {
            (definition.identity_id, frozenset(definition.dataset_columns))
            for definition in node.entity_definitions
        }
        for node_id, node in nodes_by_id.items()
    }
    errors: list[InitErrorDetails] = []
    for rel_idx, relationship in enumerate(relationships):
        endpoints = relationship.endpoints
        for link_idx, link in enumerate(relationship.links):
            for pivot_idx, pivot in enumerate(link.pivots):
                node_defs = definitions_by_node.get(pivot.node_id)
                if node_defs is None:
                    errors.append(
                        InitErrorDetails(
                            type=PydanticCustomError(
                                "pivot_reference",
                                f"pivot references unknown dataset {pivot.node_id!r}",
                            ),
                            loc=("entity_relationships", rel_idx, "links", link_idx, "pivots", pivot_idx, "node_id"),
                            input=pivot.node_id,
                        )
                    )
                    continue
                for side in (0, 1):
                    endpoint_id = endpoints[side]
                    cols = frozenset(pivot.definitions[side])
                    if (endpoint_id, cols) not in node_defs:
                        errors.append(
                            InitErrorDetails(
                                type=PydanticCustomError(
                                    "pivot_reference",
                                    f"dataset {pivot.node_id!r} has no entity definition for "
                                    f"{endpoint_id!r} with dataset_columns {list(pivot.definitions[side])!r}",
                                ),
                                loc=(
                                    "entity_relationships",
                                    rel_idx,
                                    "links",
                                    link_idx,
                                    "pivots",
                                    pivot_idx,
                                    "definitions",
                                    side,
                                ),
                                input=pivot.definitions[side],
                            )
                        )
    return errors


@dataclass(slots=True, frozen=True)
class NormalizedEntityLink:
    """One immutable normalized entity link stored in ``EntityLinkIndex`` (system design 3.4.4).

    Claims are stored normalized to endpoint order (``endpoint_a -> endpoint_b``).
    """

    endpoint_a: int
    endpoint_b: int
    reverse: bool
    multiplicity: Multiplicity
    match_existence_a: MatchExistence
    match_existence_b: MatchExistence
    relation: str
    condition: str | None
    labels: tuple[str, str] | None
    pivots: tuple[tuple[int, int], ...]


@dataclass(slots=True, frozen=True)
class EntityLinkReading:
    """Hydrated view of one entity link in one reading direction (`product/graph-model.md#3.18`)."""

    entity_link_id: str
    ordinal: int
    reading: ReadingDirection
    from_entity_id: int
    to_entity_id: int
    from_identity_id: str
    to_identity_id: str
    relation: str
    reversed_relation: bool
    condition: str | None
    multiplicity: Multiplicity
    match_existence: MatchExistence
    reverse_match_existence: MatchExistence
    labels: tuple[str, str] | None
    pivot_ordinals: tuple[tuple[int, int], ...]

    @property
    def from_label(self) -> str | None:
        if self.labels is None:
            return None
        return self.labels[0] if self.reading == "forward" else self.labels[1]

    @property
    def to_label(self) -> str | None:
        if self.labels is None:
            return None
        return self.labels[1] if self.reading == "forward" else self.labels[0]

    def unknown_fields(self) -> list[str]:
        claims = {
            "multiplicity": self.multiplicity,
            "match_existence": self.match_existence,
            "reverse_match_existence": self.reverse_match_existence,
        }
        return sorted(name for name, value in claims.items() if is_unknown(value))


class EntityLinkIndex:
    """Normalized in-memory entity and entity-link store (system design 3.4.4).

    Entities are numbered ``1..E`` in ascending ``identity_id`` order. Entity links are stored in
    a single immutable tuple of slotted ``NormalizedEntityLink`` records in YAML document order
    (``L1..LL``, direct O(1) ordinal lookup) with one nested adjacency map:
    ``entity_id -> ascending partner entity_id -> (start_ordinal, stop_ordinal)``.
    """

    def __init__(
        self,
        *,
        entities: tuple[LogicalIdentity, ...],
        identity_to_entity_id: dict[str, int],
        links: tuple[NormalizedEntityLink, ...],
    ) -> None:
        self.entities = entities
        self.identity_to_entity_id = identity_to_entity_id
        self.links = links

        # Because each endpoint pair appears at most once (3.10), all links for one pair
        # occupy one contiguous 1-based ordinal range [start, stop).
        pair_ranges: dict[tuple[int, int], tuple[int, int]] = {}
        idx = 0
        total = len(links)
        while idx < total:
            start_ord = idx + 1
            a = links[idx].endpoint_a
            b = links[idx].endpoint_b
            pair = (a, b) if a <= b else (b, a)
            if pair in pair_ranges:
                raise ValueError(f"entity links for pair {pair} must be contiguous")
            while idx < total:
                cur_a = links[idx].endpoint_a
                cur_b = links[idx].endpoint_b
                if ((cur_a, cur_b) if cur_a <= cur_b else (cur_b, cur_a)) != pair:
                    break
                idx += 1
            pair_ranges[pair] = (start_ord, idx + 1)

        raw_adj: dict[int, dict[int, tuple[int, int]]] = {}
        for (a, b), span in pair_ranges.items():
            raw_adj.setdefault(a, {})[b] = span
            if b != a:
                raw_adj.setdefault(b, {})[a] = span

        self.adjacency: dict[int, dict[int, tuple[int, int]]] = {
            entity_id: dict(sorted(partners.items()))
            for entity_id, partners in sorted(raw_adj.items())
        }
        self._pair_count = len(pair_ranges)

    @classmethod
    def from_relationships(
        cls,
        logical_identities: Iterable[LogicalIdentity],
        relationships: Sequence[EntityRelationship],
        definition_ordinals: Mapping[DefinitionKey, int],
    ) -> "EntityLinkIndex":
        sorted_entities = tuple(
            sorted(logical_identities, key=lambda item: item.identity_id)
        )
        identity_to_entity_id = {
            entity.identity_id: entity_id
            for entity_id, entity in enumerate(sorted_entities, start=1)
        }

        normalized: list[NormalizedEntityLink] = []
        for relationship in relationships:
            left_id = identity_to_entity_id[relationship.endpoints[0]]
            right_id = identity_to_entity_id[relationship.endpoints[1]]
            for link in relationship.links:
                mult, me_a, me_b = link.endpoint_order_claims()
                pivots = tuple(
                    (
                        definition_ordinals[
                            DefinitionKey(
                                pivot.node_id,
                                relationship.endpoints[0],
                                tuple(sorted(pivot.definitions[0])),
                            )
                        ],
                        definition_ordinals[
                            DefinitionKey(
                                pivot.node_id,
                                relationship.endpoints[1],
                                tuple(sorted(pivot.definitions[1])),
                            )
                        ],
                    )
                    for pivot in link.pivots
                )
                normalized.append(
                    NormalizedEntityLink(
                        endpoint_a=left_id,
                        endpoint_b=right_id,
                        reverse=link.reverse,
                        multiplicity=mult,
                        match_existence_a=me_a,
                        match_existence_b=me_b,
                        relation=link.relation,
                        condition=link.condition,
                        labels=link.labels,
                        pivots=pivots,
                    )
                )

        return cls(
            entities=sorted_entities,
            identity_to_entity_id=identity_to_entity_id,
            links=tuple(normalized),
        )

    @property
    def entity_count(self) -> int:
        return len(self.entities)

    @property
    def link_count(self) -> int:
        return len(self.links)

    @property
    def pair_count(self) -> int:
        return self._pair_count

    def entity_id_of(self, identity_id: str) -> int:
        """Resolve an authored ``identity_id`` to its snapshot-local integer ``entity_id``."""
        return self.identity_to_entity_id[identity_id]

    def identity_of(self, entity_id: int) -> LogicalIdentity:
        """Return the ``LogicalIdentity`` row for snapshot-local integer ``entity_id``."""
        if entity_id < 1 or entity_id > len(self.entities):
            raise KeyError(entity_id)
        return self.entities[entity_id - 1]

    def link(self, ordinal: int) -> NormalizedEntityLink:
        """Direct O(1) lookup of a normalized link record by 1-based ordinal ``1..link_count``."""
        if ordinal < 1 or ordinal > len(self.links):
            raise KeyError(ordinal)
        return self.links[ordinal - 1]

    def link_id(self, ordinal: int) -> str:
        """Format snapshot-local ``L<n>`` ID for a 1-based link ordinal."""
        if ordinal < 1 or ordinal > len(self.links):
            raise KeyError(ordinal)
        return ids.format_id(ids.ENTITY_LINK, ordinal)

    def ordinal_of_link_id(self, entity_link_id: str) -> int:
        """Resolve snapshot-local ``L<n>`` to its 1-based ordinal; KeyError if invalid or out of range."""
        ordinal = ids.ordinal_of(ids.ENTITY_LINK, entity_link_id)
        if ordinal is None or ordinal > len(self.links):
            raise KeyError(entity_link_id)
        return ordinal

    def link_range_for_pair(self, entity_a: int, entity_b: int) -> tuple[int, int] | None:
        """Return half-open 1-based ordinal range ``(start, stop)`` for unordered pair, or None."""
        return self.adjacency.get(entity_a, {}).get(entity_b)

    def links_for_pair(self, entity_a: int, entity_b: int) -> tuple[int, ...]:
        """Return ``entity_link_id`` ordinals for unordered pair ``(entity_a, entity_b)``."""
        span = self.link_range_for_pair(entity_a, entity_b)
        return tuple(range(span[0], span[1])) if span is not None else ()

    def links_for_entity(self, entity_id: int) -> tuple[int, ...]:
        """Return incident ``entity_link_id`` ordinals for ``entity_id`` (self links once)."""
        partners = self.adjacency.get(entity_id)
        if not partners:
            return ()
        return tuple(
            ordinal
            for start, stop in sorted(partners.values())
            for ordinal in range(start, stop)
        )

    def related_entity_ids(self, entity_id: int) -> tuple[int, ...]:
        """Related ``entity_id``s of ``entity_id`` in ascending integer (and ``identity_id``) order."""
        partners = self.adjacency.get(entity_id)
        return tuple(partners) if partners else ()

    def pivot_ordinals(self, ordinal: int) -> tuple[tuple[int, int], ...]:
        """Return ``(def_a_ordinal, def_b_ordinal)`` pairs in endpoint order for link ``ordinal``."""
        return self.link(ordinal).pivots

    def reading(self, ordinal: int, direction: ReadingDirection = "forward") -> EntityLinkReading:
        """Hydrate link ``ordinal`` in its ``forward`` or ``reverse`` reading."""
        record = self.link(ordinal)
        if direction == "forward":
            from_id, to_id = record.endpoint_a, record.endpoint_b
            reversed_relation = record.reverse
            read_mult = record.multiplicity
            read_me, read_rev_me = record.match_existence_a, record.match_existence_b
        elif direction == "reverse":
            from_id, to_id = record.endpoint_b, record.endpoint_a
            reversed_relation = not record.reverse
            read_mult = record.multiplicity.mirrored()
            read_me, read_rev_me = record.match_existence_b, record.match_existence_a
        else:
            raise ValueError(f"invalid reading direction: {direction!r}")

        return EntityLinkReading(
            entity_link_id=ids.format_id(ids.ENTITY_LINK, ordinal),
            ordinal=ordinal,
            reading=direction,
            from_entity_id=from_id,
            to_entity_id=to_id,
            from_identity_id=self.entities[from_id - 1].identity_id,
            to_identity_id=self.entities[to_id - 1].identity_id,
            relation=record.relation,
            reversed_relation=reversed_relation,
            condition=record.condition,
            multiplicity=read_mult,
            match_existence=read_me,
            reverse_match_existence=read_rev_me,
            labels=record.labels,
            pivot_ordinals=record.pivots,
        )

    def readings_from(self, ordinal: int, entity_id: int) -> tuple[EntityLinkReading, ...]:
        """Return the reading(s) of link ``ordinal`` starting at ``entity_id``.

        When endpoints differ, returns one reading (forward from endpoints[0], reverse from
        endpoints[1]). For a self pair, returns both (forward, reverse).
        """
        record = self.link(ordinal)
        if record.endpoint_a == record.endpoint_b:
            if entity_id != record.endpoint_a:
                raise ValueError(f"entity_id {entity_id} is not an endpoint of L{ordinal}")
            return (self.reading(ordinal, "forward"), self.reading(ordinal, "reverse"))
        if entity_id == record.endpoint_a:
            return (self.reading(ordinal, "forward"),)
        if entity_id == record.endpoint_b:
            return (self.reading(ordinal, "reverse"),)
        raise ValueError(f"entity_id {entity_id} is not an endpoint of L{ordinal}")

    def to_serialized(self, version: str) -> dict[str, Any]:
        """Serialize normalized links for ``entity_relationships.json`` (system design 3.4.3).

        ``entity_id`` ordinals are derived deterministically at load from ``nodes.json``'s
        sorted ``logical_identities`` rather than duplicated here.
        """
        rows: list[dict[str, Any]] = []
        for record in self.links:
            row: dict[str, Any] = {
                "endpoint_a": record.endpoint_a,
                "endpoint_b": record.endpoint_b,
                "relation": record.relation,
                "multiplicity": record.multiplicity.value,
                "match_existence": [
                    record.match_existence_a.value,
                    record.match_existence_b.value,
                ],
            }
            if record.reverse:
                row["reverse"] = True
            if record.condition is not None:
                row["condition"] = record.condition
            if record.labels is not None:
                row["labels"] = [record.labels[0], record.labels[1]]
            if record.pivots:
                row["pivots"] = [[a, b] for a, b in record.pivots]
            rows.append(row)
        return {"version": version, "links": rows}

    @classmethod
    def from_serialized(
        cls,
        document: Mapping[str, Any],
        logical_identities: Sequence[LogicalIdentity],
        *,
        definition_count: int,
    ) -> "EntityLinkIndex":
        """Reconstruct a normalized ``EntityLinkIndex`` from ``entity_relationships.json``.

        Every structural or range corruption raises ``ValueError``.
        """
        sorted_entities = tuple(
            sorted(logical_identities, key=lambda item: item.identity_id)
        )
        entity_count = len(sorted_entities)
        identity_to_entity_id = {
            entity.identity_id: entity_id
            for entity_id, entity in enumerate(sorted_entities, start=1)
        }

        if not isinstance(document, Mapping):
            raise ValueError("entity_relationships.json must be a JSON object")
        raw_links = document.get("links")
        if not isinstance(raw_links, list):
            raise ValueError("entity_relationships.json must contain a 'links' list")

        links: list[NormalizedEntityLink] = []
        seen_keys_by_pair: dict[tuple[int, int], set[tuple[str, bool, str | None]]] = {}
        for idx, item in enumerate(raw_links):
            if not isinstance(item, Mapping):
                raise ValueError(f"entity_relationships.json links[{idx}] must be an object")
            ep_a = _require_int(item, "endpoint_a", idx)
            ep_b = _require_int(item, "endpoint_b", idx)
            if not (1 <= ep_a <= entity_count and 1 <= ep_b <= entity_count):
                raise ValueError(
                    f"entity_relationships.json links[{idx}] endpoint entity_id out of range"
                )
            if ep_a > ep_b:
                raise ValueError(
                    f"entity_relationships.json links[{idx}] endpoints must be in ascending order"
                )

            if ep_a == ep_b and "reverse" in item:
                raise ValueError(
                    f"entity_relationships.json links[{idx}] reverse is not allowed on self pair"
                )
            reverse = item.get("reverse", False)
            if not isinstance(reverse, bool):
                raise ValueError(f"entity_relationships.json links[{idx}].reverse must be a boolean")

            relation = item.get("relation")
            if not isinstance(relation, str) or not relation.strip():
                raise ValueError(f"entity_relationships.json links[{idx}].relation must be non-blank")

            condition = item.get("condition")
            if condition is not None and (not isinstance(condition, str) or not condition.strip()):
                raise ValueError(
                    f"entity_relationships.json links[{idx}].condition must be non-blank when set"
                )

            dedup_key = (
                collapse_whitespace(relation),
                reverse,
                None if condition is None else collapse_whitespace(condition),
            )
            pair_keys = seen_keys_by_pair.setdefault((ep_a, ep_b), set())
            if dedup_key in pair_keys:
                raise ValueError(
                    f"entity_relationships.json links[{idx}] duplicate entity link for "
                    f"{_format_dedup_key(dedup_key)}"
                )
            pair_keys.add(dedup_key)

            raw_mult = item.get("multiplicity")
            if not isinstance(raw_mult, str) or raw_mult not in _VALID_MULTIPLICITIES:
                raise ValueError(
                    f"entity_relationships.json links[{idx}].multiplicity is invalid: {raw_mult!r}"
                )
            mult = Multiplicity(raw_mult)

            raw_me = item.get("match_existence")
            if (
                not isinstance(raw_me, list)
                or len(raw_me) != 2
                or not all(isinstance(v, str) and v in _VALID_MATCH_EXISTENCES for v in raw_me)
            ):
                raise ValueError(
                    f"entity_relationships.json links[{idx}].match_existence must be two valid values"
                )
            me_a = MatchExistence(raw_me[0])
            me_b = MatchExistence(raw_me[1])

            raw_labels = item.get("labels")
            labels: tuple[str, str] | None = None
            if raw_labels is not None:
                if (
                    not isinstance(raw_labels, list)
                    or len(raw_labels) != 2
                    or not all(isinstance(v, str) and v.strip() for v in raw_labels)
                ):
                    raise ValueError(
                        f"entity_relationships.json links[{idx}].labels must be two non-blank strings"
                    )
                labels = (raw_labels[0], raw_labels[1])
            if ep_a == ep_b:
                if labels is None:
                    raise ValueError(
                        f"entity_relationships.json links[{idx}] self pair requires labels"
                    )
                if collapse_whitespace(labels[0]) == collapse_whitespace(labels[1]):
                    raise ValueError(
                        f"entity_relationships.json links[{idx}] self pair labels must be distinct"
                    )

            raw_pivots = item.get("pivots", [])
            if not isinstance(raw_pivots, list):
                raise ValueError(f"entity_relationships.json links[{idx}].pivots must be a list")
            pivots: list[tuple[int, int]] = []
            seen_pivots: set[tuple[int, int]] = set()
            for p_idx, pair in enumerate(raw_pivots):
                if (
                    not isinstance(pair, list)
                    or len(pair) != 2
                    or isinstance(pair[0], bool)
                    or isinstance(pair[1], bool)
                    or not isinstance(pair[0], int)
                    or not isinstance(pair[1], int)
                ):
                    raise ValueError(
                        f"entity_relationships.json links[{idx}].pivots[{p_idx}] must be two integers"
                    )
                def_a, def_b = pair
                if not (1 <= def_a <= definition_count and 1 <= def_b <= definition_count):
                    raise ValueError(
                        f"entity_relationships.json links[{idx}].pivots[{p_idx}] definition ordinal out of range"
                    )
                if ep_a == ep_b and def_a == def_b:
                    raise ValueError(
                        f"entity_relationships.json links[{idx}].pivots[{p_idx}] self pair definitions must differ"
                    )
                if (def_a, def_b) in seen_pivots:
                    raise ValueError(
                        f"entity_relationships.json links[{idx}].pivots[{p_idx}] duplicate pivot {(def_a, def_b)}"
                    )
                seen_pivots.add((def_a, def_b))
                pivots.append((def_a, def_b))

            links.append(
                NormalizedEntityLink(
                    endpoint_a=ep_a,
                    endpoint_b=ep_b,
                    reverse=reverse,
                    multiplicity=mult,
                    match_existence_a=me_a,
                    match_existence_b=me_b,
                    relation=relation,
                    condition=condition,
                    labels=labels,
                    pivots=tuple(pivots),
                )
            )

        return cls(
            entities=sorted_entities,
            identity_to_entity_id=identity_to_entity_id,
            links=tuple(links),
        )

    def to_entity_relationships(self, memberships: MembershipIndex) -> list[EntityRelationship]:
        """Hydrate normalized link records back into authored ``EntityRelationship`` objects."""
        grouped: dict[tuple[str, str], list[EntityLink]] = {}
        pair_order: list[tuple[str, str]] = []
        for record in self.links:
            endpoints = (
                self.entities[record.endpoint_a - 1].identity_id,
                self.entities[record.endpoint_b - 1].identity_id,
            )
            if endpoints not in grouped:
                grouped[endpoints] = []
                pair_order.append(endpoints)

            if record.reverse:
                authored_mult = record.multiplicity.mirrored()
                authored_me = (record.match_existence_b, record.match_existence_a)
            else:
                authored_mult = record.multiplicity
                authored_me = (record.match_existence_a, record.match_existence_b)

            pivots: list[EntityLinkPivot] = []
            for def_a, def_b in record.pivots:
                key_a = memberships.key_of_ordinal(def_a)
                key_b = memberships.key_of_ordinal(def_b)
                if key_a.node_id != key_b.node_id:
                    raise ValueError(
                        f"pivot definitions D{def_a} and D{def_b} belong to different datasets"
                    )
                pivots.append(
                    EntityLinkPivot(
                        node_id=key_a.node_id,
                        definitions=(list(key_a.dataset_columns), list(key_b.dataset_columns)),
                    )
                )

            link_kwargs: dict[str, Any] = {
                "relation": record.relation,
                "condition": record.condition,
                "multiplicity": authored_mult,
                "match_existence": authored_me,
                "labels": record.labels,
                "pivots": pivots,
            }
            if record.reverse:
                link_kwargs["reverse"] = True
            grouped[endpoints].append(EntityLink(**link_kwargs))
        return [
            EntityRelationship(endpoints=endpoints, links=grouped[endpoints])
            for endpoints in pair_order
        ]


def _require_int(item: Mapping[str, Any], field: str, index: int) -> int:
    value = item.get(field)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"entity_relationships.json links[{index}].{field} must be an integer")
    return value
