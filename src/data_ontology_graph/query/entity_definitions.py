"""Entity-definition discovery over membership ordinals (system design 2.3.5)."""

from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass

from data_ontology_graph.model.derivation import MembershipIndex
from data_ontology_graph.model.enums import EntityUniverse


def _noop() -> None:
    return None


@dataclass
class EntityDefinitionDiscovery:
    memberships: MembershipIndex
    identity_id: str
    target_identity_ids: tuple[str, ...]
    primary_by_dataset: dict[str, list[int]]
    qualifying_by_dataset: dict[str, list[int]]
    node_ids: list[str]

    @property
    def dataset_count(self) -> int:
        return len(self.node_ids)

    @property
    def primary_definition_count(self) -> int:
        return sum(len(self.primary_by_dataset[node_id]) for node_id in self.node_ids)

    @property
    def qualifying_definition_count(self) -> int:
        return sum(len(self.qualifying_by_dataset[node_id]) for node_id in self.node_ids)

    def summary(self) -> list[tuple[str, int]]:
        """Every qualifying dataset as ``(node_id, definition_count)`` in ascending ``node_id`` order."""
        return [
            (node_id, len(self.qualifying_by_dataset[node_id]))
            for node_id in self.node_ids
        ]

    def all_ordinals(self, check_cancelled: Callable[[], None] = _noop) -> list[int]:
        """All qualifying definition ordinals in ascending ``D<n>`` order."""
        selected: list[int] = []
        for node_id in self.node_ids:
            check_cancelled()
            selected.extend(self.qualifying_by_dataset[node_id])
        return selected


def discover_entity_definitions(
    memberships: MembershipIndex,
    identity_id: str,
    entity_universe: list[EntityUniverse] | None,
    target_identity_ids: list[str],
    check_cancelled: Callable[[], None] = _noop,
) -> EntityDefinitionDiscovery:
    universes = set(entity_universe) if entity_universe is not None else None
    primary: dict[str, list[int]] = defaultdict(list)
    for ord_ in memberships.by_identity_ordinals.get(identity_id, ()):
        check_cancelled()
        defn = memberships.definition_by_ordinal(ord_)
        if universes is None or defn.entity_universe in universes:
            primary[memberships.node_id_by_ordinal(ord_)].append(ord_)

    selected = set(primary)
    for target in sorted(
        target_identity_ids,
        key=lambda entity: len(memberships.by_identity_ordinals.get(entity, ())),
    ):
        if not selected:
            break
        matching: set[str] = set()
        for ord_ in memberships.by_identity_ordinals.get(target, ()):
            check_cancelled()
            node_id = memberships.node_id_by_ordinal(ord_)
            if node_id in selected:
                matching.add(node_id)
        selected.intersection_update(matching)

    node_ids = sorted(selected)
    target_entities = set(target_identity_ids) - {identity_id}
    qualifying_by_dataset: dict[str, list[int]] = {}
    for node_id in node_ids:
        check_cancelled()
        primary_set = set(primary[node_id])
        qualifying: list[int] = []
        for ord_ in memberships.node_ordinals(node_id):
            if ord_ in primary_set or memberships.definition_by_ordinal(ord_).identity_id in target_entities:
                qualifying.append(ord_)
        qualifying_by_dataset[node_id] = qualifying

    return EntityDefinitionDiscovery(
        memberships=memberships,
        identity_id=identity_id,
        target_identity_ids=tuple(target_identity_ids),
        primary_by_dataset=dict(primary),
        qualifying_by_dataset=qualifying_by_dataset,
        node_ids=node_ids,
    )
