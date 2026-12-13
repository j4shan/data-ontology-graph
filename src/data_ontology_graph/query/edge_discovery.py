"""Dataset-neighbour discovery over logical-entity membership ordinals (system design 2.3.2–2.3.3)."""

from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass

from data_ontology_graph.model.derivation import MembershipIndex
from data_ontology_graph.query.neighbourhood import DirectedEdge, EdgeGroup


def _noop() -> None:
    return None


@dataclass
class EdgeDiscovery:
    memberships: MembershipIndex
    source_node_id: str
    source_ordinals: list[int]
    connected: frozenset[str]
    targets_by_identity: dict[str, list[int]]
    edge_count: int

    def summary(self, check_cancelled: Callable[[], None] = _noop) -> list[tuple[str, int, int]]:
        """Every target logical entity across eligible target datasets as
        ``(identity_id, entity_definition_count, dataset_count)``, ordered by descending
        definition count then ascending ``identity_id`` (no top-20 cut).

        Uses connected datasets (excluding source); if connected is empty while same-dataset
        edges overflow the threshold, includes the source dataset so the summary is never empty.
        """
        node_ids = self.connected
        if not node_ids and self.edge_count > 0:
            node_ids = frozenset({self.source_node_id})
        definitions: Counter[str] = Counter()
        datasets: Counter[str] = Counter()
        for node_id in node_ids:
            check_cancelled()
            node = self.memberships.nodes[node_id]
            identities = [definition.identity_id for definition in node.entity_definitions]
            definitions.update(identities)
            datasets.update(set(identities))
        ordered = sorted(definitions, key=lambda identity: (-definitions[identity], identity))
        return [(identity, definitions[identity], datasets[identity]) for identity in ordered]

    def all_groups(self, check_cancelled: Callable[[], None] = _noop) -> list[EdgeGroup]:
        """Derive every eligible directed edge grouped by source definition in ``D<n>`` order."""
        groups: list[EdgeGroup] = []
        index = self.memberships
        for src_ord in self.source_ordinals:
            check_cancelled()
            identity_id = index.definition_by_ordinal(src_ord).identity_id
            target_ords = self.targets_by_identity[identity_id]
            edges: list[DirectedEdge] = []
            src_endpoint = index.endpoint_by_ordinal(src_ord)
            for tgt_ord in target_ords:
                if tgt_ord == src_ord:
                    continue
                check_cancelled()
                edges.append(
                    DirectedEdge(
                        index.pair_by_ordinals(src_ord, tgt_ord),
                        src_endpoint,
                        index.endpoint_by_ordinal(tgt_ord),
                    )
                )
            if edges:
                groups.append(EdgeGroup(src_ord, src_endpoint, len(edges), edges))
        return groups


def discover_edges(
    memberships: MembershipIndex,
    node_id: str,
    identity_id: str | None,
    from_dataset_columns: list[str] | None,
    target_identity_ids: list[str],
    check_cancelled: Callable[[], None] = _noop,
) -> EdgeDiscovery:
    """Select the complete physical neighbourhood using ``MembershipIndex`` ordinals."""
    wanted_cols = frozenset(from_dataset_columns) if from_dataset_columns is not None else None
    source_ordinals: list[int] = []
    for ord_ in memberships.node_ordinals(node_id):
        check_cancelled()
        defn = memberships.definition_by_ordinal(ord_)
        if identity_id is not None and defn.identity_id != identity_id:
            continue
        if wanted_cols is not None and frozenset(memberships.column_names_by_ordinal(ord_)) != wanted_cols:
            continue
        source_ordinals.append(ord_)

    if identity_id is not None and not source_ordinals:
        columns = f" on {from_dataset_columns}" if from_dataset_columns else ""
        raise ValueError(f"{node_id!r} has no entity definition of {identity_id!r}{columns}")

    source_identities = {memberships.definition_by_ordinal(ord_).identity_id for ord_ in source_ordinals}
    targets: set[str] = {
        memberships.node_id_by_ordinal(ord_)
        for ident in source_identities
        for ord_ in memberships.by_identity_ordinals.get(ident, ())
    }
    for target_identity in target_identity_ids:
        check_cancelled()
        targets.intersection_update(
            memberships.node_id_by_ordinal(ord_)
            for ord_ in memberships.by_identity_ordinals.get(target_identity, ())
        )

    connected = frozenset(targets - {node_id})
    targets_by_identity: dict[str, list[int]] = {}
    for ident in source_identities:
        check_cancelled()
        targets_by_identity[ident] = [
            ord_
            for ord_ in memberships.by_identity_ordinals.get(ident, ())
            if memberships.node_id_by_ordinal(ord_) in targets
        ]

    edge_count = 0
    for src_ord in source_ordinals:
        check_cancelled()
        ident = memberships.definition_by_ordinal(src_ord).identity_id
        tgt_ords = targets_by_identity[ident]
        src_in_targets = memberships.node_id_by_ordinal(src_ord) in targets
        edge_count += len(tgt_ords) - int(src_in_targets)

    return EdgeDiscovery(
        memberships=memberships,
        source_node_id=node_id,
        source_ordinals=source_ordinals,
        connected=connected,
        targets_by_identity=targets_by_identity,
        edge_count=edge_count,
    )
