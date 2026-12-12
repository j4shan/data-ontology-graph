from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, TypeAdapter, ValidationError, model_validator
from pydantic_core import InitErrorDetails, PydanticCustomError

from data_ontology_graph.model import ids
from data_ontology_graph.model.dataset import DatasetNode, duplicate_accessor_entries
from data_ontology_graph.model.derivation import MembershipIndex
from data_ontology_graph.model.entity_relationship import (
    EntityLinkIndex,
    EntityRelationship,
    duplicate_pair_errors,
    pivot_reference_errors,
)
from data_ontology_graph.model.intermediary import LogicalIdentity
from data_ontology_graph.model.relationship import JoinAnnotation


_RELATIONSHIPS_ADAPTER = TypeAdapter(list[EntityRelationship])


class GraphSnapshot(BaseModel):
    """Validated, immutable-by-convention graph snapshot (system design 3.4.1–3.4.4).

    ``entity_link_index`` is the single authoritative in-memory store for cross-entity links.
    Authored ``entity_relationships`` may be passed at construction and are immediately normalized
    into ``entity_link_index`` without retaining a duplicate list of authored objects.
    """

    model_config = ConfigDict(extra="forbid")

    version: str = Field(
        pattern=r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$",
        description="The UTC build time to the second; it identifies the published data.",
    )
    logical_identities: list[LogicalIdentity] = Field(default_factory=list)
    nodes: list[DatasetNode]
    annotations: list[JoinAnnotation] = Field(default_factory=list)
    _nodes_by_id: dict[str, DatasetNode] = PrivateAttr()
    _memberships: MembershipIndex = PrivateAttr()
    _entity_links: EntityLinkIndex = PrivateAttr()
    _column_base_ordinals: dict[str, int] = PrivateAttr()

    @model_validator(mode="wrap")
    @classmethod
    def _build_and_normalize(cls, data: Any, handler: Any) -> "GraphSnapshot":
        raw_relationships: Any = None
        if isinstance(data, Mapping) and "entity_relationships" in data:
            cleaned = dict(data)
            raw_relationships = cleaned.pop("entity_relationships")
        else:
            cleaned = data

        snapshot: GraphSnapshot = handler(cleaned)
        relationships = (
            _RELATIONSHIPS_ADAPTER.validate_python(raw_relationships)
            if raw_relationships is not None
            else []
        )
        snapshot._finalize(relationships=relationships)
        return snapshot

    def _finalize(
        self,
        *,
        relationships: Sequence[EntityRelationship] = (),
        preloaded_relationships_doc: Mapping[str, Any] | None = None,
    ) -> None:
        errors: list[InitErrorDetails] = []
        seen_nodes: set[str] = set()
        for idx, node in enumerate(self.nodes):
            if node.node_id in seen_nodes:
                errors.append(
                    InitErrorDetails(
                        type=PydanticCustomError(
                            "duplicate_node_id",
                            f"node_id values must be unique: {node.node_id!r}",
                        ),
                        loc=("nodes", idx, "node_id"),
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

        seen_identities: set[str] = set()
        for idx, identity in enumerate(self.logical_identities):
            if identity.identity_id in seen_identities:
                errors.append(
                    InitErrorDetails(
                        type=PydanticCustomError(
                            "duplicate_identity_id",
                            "logical entity ID (identity_id) values must be unique",
                        ),
                        loc=("logical_identities", idx, "identity_id"),
                        input=identity.identity_id,
                    )
                )
            seen_identities.add(identity.identity_id)

        for node_idx, node in enumerate(self.nodes):
            for def_idx, definition in enumerate(node.entity_definitions):
                if definition.identity_id not in seen_identities:
                    errors.append(
                        InitErrorDetails(
                            type=PydanticCustomError(
                                "unknown_logical_entity",
                                f"node {node.node_id} references unknown logical entity "
                                f"{definition.identity_id}",
                            ),
                            loc=("nodes", node_idx, "entity_definitions", def_idx, "identity_id"),
                            input=definition.identity_id,
                        )
                    )

        for rel_idx, relationship in enumerate(relationships):
            unknown = sorted(set(relationship.endpoints) - seen_identities)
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

        errors.extend(duplicate_pair_errors(relationships))

        nodes_by_id = {
            node.node_id: node for node in sorted(self.nodes, key=lambda item: item.node_id)
        }
        errors.extend(pivot_reference_errors(relationships, nodes_by_id))

        if errors:
            raise ValidationError.from_exception_data(self.__class__.__name__, errors)

        memberships = MembershipIndex(nodes_by_id)
        if preloaded_relationships_doc is not None:
            entity_links = EntityLinkIndex.from_serialized(
                preloaded_relationships_doc,
                self.logical_identities,
                definition_count=memberships.entity_definition_count,
            )
            # Verify each pivot's two definitions belong to the same dataset and matching endpoints.
            for link_idx, record in enumerate(entity_links.links):
                ep_a_id = entity_links.entities[record.endpoint_a - 1].identity_id
                ep_b_id = entity_links.entities[record.endpoint_b - 1].identity_id
                for p_idx, (def_a, def_b) in enumerate(record.pivots):
                    key_a = memberships.key_of_ordinal(def_a)
                    key_b = memberships.key_of_ordinal(def_b)
                    if key_a.node_id != key_b.node_id:
                        raise ValueError(
                            f"entity_relationships.json links[{link_idx}].pivots[{p_idx}] "
                            f"definitions D{def_a} and D{def_b} belong to different datasets"
                        )
                    if key_a.identity_id != ep_a_id or key_b.identity_id != ep_b_id:
                        raise ValueError(
                            f"entity_relationships.json links[{link_idx}].pivots[{p_idx}] "
                            "definition identities do not match link endpoints"
                        )
        else:
            entity_links = EntityLinkIndex.from_relationships(
                self.logical_identities,
                relationships,
                memberships.ordinals,
            )

        base_ordinals: dict[str, int] = {}
        next_ordinal = 1
        for node_id, node in nodes_by_id.items():
            base_ordinals[node_id] = next_ordinal
            next_ordinal += len(node.columns)

        annotated: set[str] = set()
        for annotation in self.annotations:
            if annotation.edge_id in annotated:
                raise ValueError("annotation edge_id values must be unique")
            annotated.add(annotation.edge_id)
            try:
                memberships.resolve(annotation.edge_id)
            except KeyError:
                raise ValueError(f"annotation references unknown edge {annotation.edge_id}")

        self._nodes_by_id = nodes_by_id
        self._memberships = memberships
        self._entity_links = entity_links
        self._column_base_ordinals = base_ordinals

    @classmethod
    def from_serialized_parts(
        cls,
        *,
        version: str,
        logical_identities: list[LogicalIdentity],
        nodes: list[DatasetNode],
        annotations: list[JoinAnnotation],
        relationships_doc: Mapping[str, Any] | None = None,
    ) -> "GraphSnapshot":
        """Construct a snapshot from persisted artifact files, building ``MembershipIndex`` once."""
        snapshot = cls.model_construct(
            version=version,
            logical_identities=logical_identities,
            nodes=nodes,
            annotations=annotations,
        )
        # Validate top-level version format explicitly since model_construct skips field checks.
        if not isinstance(version, str) or not cls.model_fields["version"].metadata:
            cls.model_validate({"version": version, "nodes": nodes, "logical_identities": logical_identities})
        else:
            # Lightweight validation of version regex via field check:
            import re
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", version):
                raise ValueError(f"invalid snapshot version: {version!r}")
        snapshot._finalize(preloaded_relationships_doc=relationships_doc)
        return snapshot

    @property
    def memberships(self) -> MembershipIndex:
        return self._memberships

    @property
    def entity_link_index(self) -> EntityLinkIndex:
        """Sole authoritative normalized entity and entity-link index (system design 3.4.4)."""
        return self._entity_links

    @property
    def nodes_by_id(self) -> dict[str, DatasetNode]:
        """Dataset nodes by ``node_id`` in ascending order, built once at load."""
        return self._nodes_by_id

    def hydrated_entity_relationships(self) -> list[EntityRelationship]:
        """Hydrate authored ``EntityRelationship`` models on demand from ``entity_link_index``."""
        return self._entity_links.to_entity_relationships(self._memberships)

    def column_base_ordinal(self, node_id: str) -> int:
        """The 1-based ``C`` ordinal of position 0 for dataset ``node_id``."""
        return self._column_base_ordinals[node_id]

    def column_id(self, node_id: str, name: str) -> str:
        """The snapshot-local ID ``C<n>`` of a dataset's column (system design 3.6.1)."""
        position = self._nodes_by_id[node_id].column_position(name)
        return ids.format_id(ids.COLUMN, self._column_base_ordinals[node_id] + position)

    def column_id_by_position(self, node_id: str, position: int) -> str:
        """The snapshot-local ID ``C<n>`` for a 0-based column position on ``node_id``."""
        node = self._nodes_by_id[node_id]
        if position < 0 or position >= len(node.columns):
            raise IndexError(position)
        return ids.format_id(ids.COLUMN, self._column_base_ordinals[node_id] + position)

    def annotation_map(self) -> dict[str, JoinAnnotation]:
        return {annotation.edge_id: annotation for annotation in self.annotations}


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def snapshot_version(moment: datetime | None = None) -> str:
    """The snapshot version for a build at `moment` (default now): UTC, second resolution."""
    return (moment or now_utc()).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
