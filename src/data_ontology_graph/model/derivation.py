"""Logical-entity memberships and relationships derived only when consumed."""

from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass

from data_ontology_graph.model import ids
from data_ontology_graph.model.dataset import DatasetNode, DefinitionKey, EntityDefinition
from data_ontology_graph.model.enums import EntityUniverse, MatchExistence, Multiplicity
from data_ontology_graph.model.relationship import (
    JoinEndpoint,
    JoinRelationship,
    RelationshipDirection,
)


_MULTIPLICITY = {
    (True, True): Multiplicity.ONE_TO_ONE,
    (False, True): Multiplicity.MANY_TO_ONE,
    (True, False): Multiplicity.ONE_TO_MANY,
    (False, False): Multiplicity.MANY_TO_MANY,
}


def multiplicity_between(source_unique: object, target_unique: object) -> Multiplicity:
    """Multiplicity from a key with ``source_unique`` to one with ``target_unique``."""
    return _MULTIPLICITY.get((source_unique, target_unique), Multiplicity.UNKNOWN)


def derived_multiplicity(source: EntityDefinition, target: EntityDefinition) -> Multiplicity:
    """Multiplicity from ``source`` to ``target``, from the uniqueness of both."""
    return multiplicity_between(source.unique, target.unique)


def contained(source: EntityDefinition, target: EntityDefinition) -> bool | None:
    """Whether ``source``'s key values are all among ``target``'s; None when unknown."""
    if source.conforming() and target.entity_universe == EntityUniverse.COMPLETE:
        return True
    if (
        source.entity_universe == EntityUniverse.COMPLETE
        and target.entity_universe == EntityUniverse.PARTIAL
    ):
        return False
    return None


def derived_match_existence(
    source: EntityDefinition, target: EntityDefinition
) -> MatchExistence:
    """Whether every ``source`` record has a match in ``target``."""
    containment = contained(source, target)
    if source.total is False or containment is False:
        return MatchExistence.OPTIONAL
    if source.total is True and containment is True:
        return MatchExistence.ALWAYS
    return MatchExistence.UNKNOWN


def step_multiplicity(source: EntityDefinition, target: EntityDefinition) -> Multiplicity:
    """Multiplicity from ``source``'s logical entity to ``target``'s on their common records.

    The two definitions are of different logical entities on one dataset (graph-model 3.16). A
    unique ``source`` puts each instance of its entity in at most one record, so it reaches at
    most one instance of ``target``'s entity: ``many:1``.
    """
    return multiplicity_between(target.unique, source.unique)


def step_match_existence(target: EntityDefinition) -> MatchExistence:
    """Whether every common record has a value of ``target``'s logical entity (graph-model 3.17).

    A ``complete`` definition conforms by definition (graph-model 1.13).
    """
    if target.total is False:
        return MatchExistence.OPTIONAL
    if target.total is True and target.conforming() is True:
        return MatchExistence.ALWAYS
    return MatchExistence.UNKNOWN


def derived_direction(source: EntityDefinition, target: EntityDefinition) -> RelationshipDirection:
    return RelationshipDirection(
        multiplicity=derived_multiplicity(source, target),
        match_existence=derived_match_existence(source, target),
    )


@dataclass(slots=True, frozen=True)
class _DefinitionEntry:
    """One entity definition indexed by its 1-based ``D<n>`` ordinal."""

    node_id: str
    definition: EntityDefinition
    column_positions: tuple[int, ...]
    key: DefinitionKey


class MembershipIndex:
    """Logical-entity memberships, one entry per entity definition keyed by ``D<n>`` ordinal.

    A relationship is derived fresh from two entity definitions when requested (graph-model 3.1).
    The index neither stores nor lists relationships, and caches none. Each definition is
    numbered from 1 over nodes in ascending ``node_id`` order then each node's
    ``entity_definitions`` in YAML order, and a relationship's ``edge_id`` joins its
    endpoints' IDs (system design 3.3.1, 3.6.1).
    """

    def __init__(self, nodes: Mapping[str, DatasetNode]) -> None:
        self.nodes = dict(sorted(nodes.items()))
        """Dataset nodes by ``node_id`` in ascending order; each holds its entity definitions."""
        entries: list[_DefinitionEntry] = []
        node_ranges: dict[str, tuple[int, int]] = {}
        by_identity_ordinals: dict[str, list[int]] = defaultdict(list)
        by_identity_keys: dict[str, list[DefinitionKey]] = defaultdict(list)
        ordinals: dict[DefinitionKey, int] = {}
        definitions: dict[DefinitionKey, EntityDefinition] = {}

        for node_id, node in self.nodes.items():
            start_ord = len(entries) + 1
            for def_idx, definition in enumerate(node.entity_definitions):
                key = definition.key(node_id)
                if key in ordinals:
                    raise ValueError(
                        "entity definitions must be unique by identity_id and dataset_columns"
                    )
                ordinal = len(entries) + 1
                col_positions = node.definition_column_positions(def_idx)
                entries.append(_DefinitionEntry(node_id, definition, col_positions, key))
                ordinals[key] = ordinal
                definitions[key] = definition
                by_identity_ordinals[definition.identity_id].append(ordinal)
                by_identity_keys[definition.identity_id].append(key)
            node_ranges[node_id] = (start_ord, len(entries) + 1)

        self._entries: tuple[_DefinitionEntry, ...] = tuple(entries)
        self.node_ordinal_ranges: dict[str, tuple[int, int]] = node_ranges
        """Contiguous 1-based half-open ``[start, stop)`` ``D<n>`` ordinal range per dataset."""
        self.by_identity_ordinals: dict[str, tuple[int, ...]] = {
            identity: tuple(ords) for identity, ords in by_identity_ordinals.items()
        }
        """Sorted 1-based definition ordinals per logical entity."""
        self.definitions: dict[DefinitionKey, EntityDefinition] = definitions
        self.ordinals: dict[DefinitionKey, int] = ordinals
        self.by_identity: dict[str, list[DefinitionKey]] = {
            identity: sorted(keys) for identity, keys in by_identity_keys.items()
        }
        """Definition keys per logical entity in ascending ``DefinitionKey`` order."""

    @property
    def entity_definition_count(self) -> int:
        return len(self._entries)

    @staticmethod
    def endpoint(key: DefinitionKey) -> JoinEndpoint:
        """The entity definition ``key`` as a relationship endpoint (graph-model 3.1)."""
        return JoinEndpoint(
            node_id=key.node_id, identity_id=key.identity_id, dataset_columns=list(key.dataset_columns),
        )

    def definition_id(self, key: DefinitionKey) -> str:
        """The snapshot-local ID of the entity definition ``key`` (system design 3.6.1)."""
        return ids.format_id(ids.DEFINITION, self.ordinals[key])

    def key_of_ordinal(self, ordinal: int) -> DefinitionKey:
        """Resolve a 1-based definition ordinal ``D<ordinal>`` to its ``DefinitionKey``."""
        if ordinal < 1 or ordinal > len(self._entries):
            raise KeyError(ordinal)
        return self._entries[ordinal - 1].key

    def definition_by_ordinal(self, ordinal: int) -> EntityDefinition:
        """Resolve a 1-based definition ordinal to its ``EntityDefinition``."""
        if ordinal < 1 or ordinal > len(self._entries):
            raise KeyError(ordinal)
        return self._entries[ordinal - 1].definition

    def node_id_by_ordinal(self, ordinal: int) -> str:
        """Resolve a 1-based definition ordinal to its owning ``node_id``."""
        if ordinal < 1 or ordinal > len(self._entries):
            raise KeyError(ordinal)
        return self._entries[ordinal - 1].node_id

    def column_positions_by_ordinal(self, ordinal: int) -> tuple[int, ...]:
        """Resolve a 1-based definition ordinal to its interned sorted column-position tuple."""
        if ordinal < 1 or ordinal > len(self._entries):
            raise KeyError(ordinal)
        return self._entries[ordinal - 1].column_positions

    def node_ordinals(self, node_id: str) -> range:
        """Contiguous 1-based ``D<n>`` ordinals of dataset ``node_id`` in YAML order."""
        start, stop = self.node_ordinal_ranges[node_id]
        return range(start, stop)

    def definition_keys(self, node_id: str) -> list[DefinitionKey]:
        """The dataset's entity definitions in ascending key order; KeyError for an unknown dataset."""
        start, stop = self.node_ordinal_ranges[node_id]
        return sorted(self._entries[ord_ - 1].key for ord_ in range(start, stop))

    def degree(self, node_id: str) -> int:
        """Outgoing directed edges, counting a same-dataset relationship twice."""
        start, stop = self.node_ordinal_ranges[node_id]
        return sum(
            len(self.by_identity_ordinals[self._entries[ord_ - 1].definition.identity_id]) - 1
            for ord_ in range(start, stop)
        )

    def edge_order(self, left: DefinitionKey, right: DefinitionKey) -> tuple[int, int]:
        """The relationship's endpoint ordinals in ascending order, its sort key."""
        if left == right or left.identity_id != right.identity_id:
            raise ValueError("a relationship requires two distinct definitions of the same logical entity")
        low, high = sorted((self.ordinals[left], self.ordinals[right]))
        return low, high

    def edge_id(self, left: DefinitionKey, right: DefinitionKey) -> str:
        return ids.edge_id(*self.edge_order(left, right))

    def resolve(self, edge_id: str) -> tuple[DefinitionKey, DefinitionKey]:
        """The canonical endpoint pair an ``edge_id`` names; KeyError when it names none."""
        ordinals = ids.edge_ordinals(edge_id)
        if ordinals is None or ordinals[1] > len(self._entries):
            raise KeyError(edge_id)
        left = self._entries[ordinals[0] - 1].key
        right = self._entries[ordinals[1] - 1].key
        if left.identity_id != right.identity_id:
            raise KeyError(edge_id)
        return left, right

    def pair(self, left: DefinitionKey, right: DefinitionKey) -> JoinRelationship:
        a, b = sorted((left, right), key=lambda key: self.ordinals[key])
        return JoinRelationship(
            edge_id=self.edge_id(a, b),
            endpoint_a=self.endpoint(a), endpoint_b=self.endpoint(b),
            a_to_b=derived_direction(self.definitions[a], self.definitions[b]),
            b_to_a=derived_direction(self.definitions[b], self.definitions[a]),
        )

    def relationship(self, edge_id: str) -> JoinRelationship:
        """The relationship an existing ``edge_id`` names; KeyError when it names none."""
        return self.pair(*self.resolve(edge_id))
