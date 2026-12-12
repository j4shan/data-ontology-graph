"""In-memory graph read service backing the JSON-RPC 2.0 interface (system design §2)."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
from threading import Event
from typing import Any

from data_ontology_graph.model import ids
from data_ontology_graph.model.dataset import DatasetGrain, DatasetNode
from data_ontology_graph.model.entity_relationship import EntityLinkReading
from data_ontology_graph.model.enums import EntityUniverse
from data_ontology_graph.model.intermediary import LogicalIdentity
from data_ontology_graph.model.relationship import JoinRelationship
from data_ontology_graph.model.snapshot import GraphSnapshot
from data_ontology_graph.query import entity_paths
from data_ontology_graph.query.edge_discovery import discover_edges
from data_ontology_graph.query.entity_definitions import discover_entity_definitions
from data_ontology_graph.query.entity_paths import RequestCancelledError
from data_ontology_graph.query.neighbourhood import (
    DirectedEdge,
    EdgeGroup,
    MembershipDirectedEdges,
    directed_edge_from,
)
from data_ontology_graph.service.contracts import (
    ConnectingSubgraphResult,
    ConnectingSubgraphsFilterReport,
    DatasetDetail,
    DatasetEdgesRequest,
    DatasetEdgesResponse,
    DatasetRequest,
    EntityDefinitionsRequest,
    EntityDefinitionsResponse,
    EntityLinkGroup,
    EntityLinkReadingItem,
    EntityLinksRequest,
    EntityLinksResponse,
    FindConnectingSubgraphsRequest,
    FindConnectingSubgraphsResponse,
    FindIndependentRoutesRequest,
    FindIndependentRoutesResponse,
    FindPathsRequest,
    FindPathsResponse,
    HydratedPivot,
    IndependentRoutesFilterReport,
    IndependentRoutesResult,
    PathFilterReport,
    PathRelaxation,
    PathRouteResult,
    PathStep,
    PivotDefinitionRef,
    RelationshipDetail,
    RelationshipRequest,
    RouteLeg,
    SearchRequest,
    SearchResponse,
    SnapshotInfo,
    StepLink,
    SubgraphPair,
    ThroughEntity,
)
from data_ontology_graph.service.search import LexicalSearchIndex
from data_ontology_graph.service.tables import (
    DEFINITION_HEADER,
    ResponseFormat,
    collection,
    to_table,
)
from data_ontology_graph.service.views import (
    COLUMN_FIELDS,
    Detail,
    View,
    definition_label,
    pick,
)


DEFAULT_THRESHOLD = 200
"""Default fixed server item-count threshold for neighbourhood & path-link bounds (5.2)."""


def _check_cancel(cancel_event: Event | None) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise RequestCancelledError("graph navigation request cancelled")


class GraphReadIndex:
    def __init__(self, snapshot: GraphSnapshot) -> None:
        self.snapshot = snapshot
        self.nodes = snapshot.nodes_by_id
        self.identities = {
            identity.identity_id: identity for identity in snapshot.logical_identities
        }
        self.memberships = snapshot.memberships
        self.definitions = self.memberships.definitions
        self.directed_edges = MembershipDirectedEdges(self.memberships)
        self.annotations = snapshot.annotation_map()
        self.entity_link_index = snapshot.entity_link_index
        self.search = LexicalSearchIndex(snapshot)


class GraphReadService:
    def __init__(
        self,
        snapshot: GraphSnapshot,
        *,
        entity_link_threshold: int = DEFAULT_THRESHOLD,
        dataset_edge_threshold: int = DEFAULT_THRESHOLD,
        entity_definition_threshold: int = DEFAULT_THRESHOLD,
        dataset_item_threshold: int = DEFAULT_THRESHOLD,
        path_link_threshold: int = DEFAULT_THRESHOLD,
    ) -> None:
        for name, value in (
            ("entity_link_threshold", entity_link_threshold),
            ("dataset_edge_threshold", dataset_edge_threshold),
            ("entity_definition_threshold", entity_definition_threshold),
            ("dataset_item_threshold", dataset_item_threshold),
            ("path_link_threshold", path_link_threshold),
        ):
            if value < 1:
                raise ValueError(f"{name} must be positive")
        self.index = GraphReadIndex(snapshot)
        self.entity_link_threshold = entity_link_threshold
        self.dataset_edge_threshold = dataset_edge_threshold
        self.entity_definition_threshold = entity_definition_threshold
        self.dataset_item_threshold = dataset_item_threshold
        self.path_link_threshold = path_link_threshold

    def snapshot_info(self) -> SnapshotInfo:
        snapshot = self.index.snapshot
        return SnapshotInfo(
            version=snapshot.version,
            node_count=len(snapshot.nodes),
            entity_definition_count=self.index.memberships.entity_definition_count,
            identity_count=len(snapshot.logical_identities),
            entity_relationship_count=self.index.entity_link_index.pair_count,
            entity_link_count=self.index.entity_link_index.link_count,
        )

    def search(self, request: SearchRequest) -> SearchResponse:
        normalized, groups, truncated = self.index.search.search(
            request.query,
            request.limit,
            request.kind,
        )
        return SearchResponse(
            snapshot=self.snapshot_info(),
            query=request.query,
            normalized_query=normalized,
            groups=groups,
            truncated=truncated,
        )

    def get_entity_definitions(
        self,
        identity_id: str,
        entity_universe: list[EntityUniverse] | None = None,
        target_identity_ids: list[str] | None = None,
        response_format: ResponseFormat = "table",
        cancel_event: Event | None = None,
    ) -> EntityDefinitionsResponse:
        request = EntityDefinitionsRequest(
            identity_id=identity_id,
            entity_universe=entity_universe,
            target_identity_ids=target_identity_ids if target_identity_ids is not None else [],
            response_format=response_format,
        )
        identity = self._identity(request.identity_id)
        for target_identity in request.target_identity_ids:
            self._identity(target_identity)

        def check_cancelled() -> None:
            _check_cancel(cancel_event)

        check_cancelled()
        discovery = discover_entity_definitions(
            self.index.memberships,
            request.identity_id,
            request.entity_universe,
            request.target_identity_ids,
            check_cancelled,
        )
        qualifying_count = discovery.qualifying_definition_count
        common = dict(
            snapshot=self.snapshot_info(),
            identity_id=identity.identity_id,
            name=identity.name,
            description=identity.description,
            synonyms=identity.synonyms,
            entity_universe=request.entity_universe,
            target_identity_ids=request.target_identity_ids,
            dataset_count=discovery.dataset_count,
            primary_definition_count=discovery.primary_definition_count,
            qualifying_definition_count=qualifying_count,
            threshold=self.entity_definition_threshold,
        )
        if qualifying_count > self.entity_definition_threshold:
            return EntityDefinitionsResponse(
                **common,
                detail_omitted=True,
                summary=discovery.summary(),
            )

        ordinals = discovery.all_ordinals(check_cancelled)
        definitions = []
        for ord_ in ordinals:
            check_cancelled()
            node_id = self.index.memberships.node_id_by_ordinal(ord_)
            definitions.append({"node_id": node_id, **self._definition_payload_by_ordinal(ord_)})
        datasets = []
        for node_id in discovery.node_ids:
            check_cancelled()
            datasets.append(self._dataset_record(node_id, "standard"))

        return EntityDefinitionsResponse(
            **common,
            detail_omitted=False,
            entity_definitions=collection(definitions, DEFINITION_HEADER, request.response_format),
            datasets=collection(
                datasets,
                list(View.resolve("standard").record_fields()),
                request.response_format,
            ),
        )

    def get_dataset(
        self,
        node_id: str,
        *,
        detail: Detail = "standard",
        column_names: list[str] | None = None,
        column_query: str | None = None,
        identity_ids: list[str] | None = None,
    ) -> DatasetDetail:
        request = DatasetRequest(
            node_id=node_id,
            detail=detail,
            column_names=column_names,
            column_query=column_query,
            identity_ids=identity_ids,
        )
        node = self._node(request.node_id)
        if request.identity_ids is not None:
            for ident in request.identity_ids:
                self._identity(ident)

        col_filtered = request.column_names is not None or request.column_query is not None
        def_filtered = request.identity_ids is not None

        base_col_ord = self.index.snapshot.column_base_ordinal(node.node_id)
        wanted_names = set(request.column_names or ())
        needle = request.column_query.casefold() if request.column_query is not None else None
        matched_columns: list[tuple[int, Any]] = []
        for pos, col in enumerate(node.columns):
            if col_filtered:
                if not _column_matches(col.name, wanted_names, needle):
                    continue
            matched_columns.append((base_col_ord + pos, col))

        wanted_identities = set(request.identity_ids) if request.identity_ids is not None else None
        matched_def_ordinals: list[int] = []
        for def_ord in self.index.memberships.node_ordinals(node.node_id):
            defn = self.index.memberships.definition_by_ordinal(def_ord)
            if wanted_identities is not None and defn.identity_id not in wanted_identities:
                continue
            matched_def_ordinals.append(def_ord)

        threshold = self.dataset_item_threshold
        collapse_cols = False
        collapse_defs = False
        if request.detail == "standard" and (
            len(matched_columns) + len(matched_def_ordinals) > threshold
        ):
            cols_fit = col_filtered and len(matched_columns) <= threshold
            defs_fit = def_filtered and len(matched_def_ordinals) <= threshold
            if cols_fit and not defs_fit:
                collapse_defs = True
            elif defs_fit and not cols_fit:
                collapse_cols = True
            else:
                collapse_cols = True
                collapse_defs = True

        detail_omitted = collapse_cols or collapse_defs
        columns_out: list[dict[str, Any]] | None = None
        column_summary: list[str] | None = None
        if collapse_cols:
            column_summary = [col.name for _, col in matched_columns]
        else:
            columns_out = [
                {
                    "id": ids.format_id(ids.COLUMN, col_ord),
                    "name": col.name,
                    "description": col.description,
                }
                for col_ord, col in matched_columns
            ]

        defs_out: list[dict[str, Any]] | None = None
        def_summary: list[tuple[str, list[str]]] | None = None
        if collapse_defs:
            def_summary = [
                (
                    self.index.memberships.definition_by_ordinal(def_ord).identity_id,
                    list(self.index.memberships.column_names_by_ordinal(def_ord)),
                )
                for def_ord in matched_def_ordinals
            ]
        else:
            defs_out = [
                self._definition_payload_by_ordinal(def_ord) for def_ord in matched_def_ordinals
            ]

        return DatasetDetail(
            snapshot=self.snapshot_info(),
            node_id=node.node_id,
            qualified_name=node.qualified_name,
            description=node.description,
            accessor=node.accessor.model_dump(mode="json"),
            grain=_serialized_grain(node),
            unknown_fields=node.unknown_fields(),
            detail=request.detail,
            threshold=threshold,
            detail_omitted=detail_omitted,
            column_count=len(node.columns),
            entity_definition_count=len(node.entity_definitions),
            filtered=col_filtered or def_filtered,
            columns=columns_out,
            entity_definitions=defs_out,
            column_summary=column_summary,
            entity_definition_summary=def_summary,
        )

    def get_relationship(
        self,
        edge_id: str,
        from_node_id: str | None = None,
        response_format: ResponseFormat = "table",
        from_dataset_columns: list[str] | None = None,
    ) -> RelationshipDetail:
        request = RelationshipRequest(
            edge_id=edge_id,
            from_node_id=from_node_id,
            from_dataset_columns=from_dataset_columns,
            response_format=response_format,
        )
        relationship = self._edge(request.edge_id)
        edge = None
        if request.from_node_id is not None:
            edge = self._edge_from(relationship, request.from_node_id, request.from_dataset_columns)
        objects = _GraphObjects(self, request.response_format)
        record = objects.add_relationship(relationship)
        view = View.resolve("standard", None)
        return RelationshipDetail(
            snapshot=self.snapshot_info(),
            **record,
            from_node_id=request.from_node_id,
            from_dataset_columns=list(edge.source.dataset_columns) if edge else None,
            edge_fields=list(view.edge) if edge else None,
            edge=self._edge_array(edge, view) if edge else None,
            datasets=objects.datasets(),
            entity_definitions=objects.entity_definitions(),
        )

    def get_dataset_edges(
        self,
        node_id: str,
        response_format: ResponseFormat = "table",
        detail: Detail = "standard",
        fields: dict[str, list[str]] | None = None,
        identity_id: str | None = None,
        from_dataset_columns: list[str] | None = None,
        target_identity_ids: list[str] | None = None,
        cancel_event: Event | None = None,
    ) -> DatasetEdgesResponse:
        request = DatasetEdgesRequest(
            node_id=node_id,
            response_format=response_format,
            detail=detail,
            fields=fields or {},
            identity_id=identity_id,
            from_dataset_columns=from_dataset_columns,
            target_identity_ids=target_identity_ids if target_identity_ids is not None else [],
        )
        self._node(request.node_id)
        for target_identity in request.target_identity_ids:
            self._identity(target_identity)
        projection = View.resolve(request.detail, request.fields)

        def check_cancelled() -> None:
            _check_cancel(cancel_event)

        check_cancelled()
        discovery = discover_edges(
            self.index.memberships,
            request.node_id,
            request.identity_id,
            request.from_dataset_columns,
            request.target_identity_ids,
            check_cancelled,
        )
        echo_from_columns = (
            list(self.index.memberships.column_names_by_ordinal(discovery.source_ordinals[0]))
            if request.from_dataset_columns is not None
            else None
        )
        common = dict(
            snapshot=self.snapshot_info(),
            node_id=request.node_id,
            identity_id=request.identity_id,
            from_dataset_columns=echo_from_columns,
            target_identity_ids=request.target_identity_ids,
            detail=projection.detail,
            fields=projection.added,
            edge_count=discovery.edge_count,
            fan_out_count=len(discovery.connected),
            threshold=self.dataset_edge_threshold,
        )
        if request.detail == "standard" and discovery.edge_count > self.dataset_edge_threshold:
            return DatasetEdgesResponse(
                **common,
                detail_omitted=True,
                summary=discovery.summary(check_cancelled),
            )

        groups = discovery.all_groups(check_cancelled)
        targets = sorted(
            {edge.target.node_id for group in groups for edge in group.edges} - {request.node_id}
        )
        datasets = [
            self._dataset_values(request.node_id, 0, groups, projection, check_cancelled),
        ]
        for target in targets:
            check_cancelled()
            datasets.append(self._dataset_values(target, 1, None, projection, check_cancelled))
        return DatasetEdgesResponse(
            **common,
            detail_omitted=False,
            **self._present(datasets, projection, request.response_format, check_cancelled),
        )

    def get_entity_links(
        self,
        request: EntityLinksRequest,
        cancel_event: Event | None = None,
    ) -> EntityLinksResponse:
        identity = self._identity(request.identity_id)
        for avoided in request.avoid_identity_ids:
            self._identity(avoided)
        for target in request.target_identity_ids:
            self._identity(target)

        _check_cancel(cancel_event)
        link_index = self.index.entity_link_index
        start_eid = link_index.entity_id_of(request.identity_id)
        avoid_eids = frozenset(link_index.entity_id_of(i) for i in request.avoid_identity_ids)
        target_eids = (
            frozenset(link_index.entity_id_of(i) for i in request.target_identity_ids)
            if request.target_identity_ids
            else None
        )
        mult_set = frozenset(request.multiplicity) if request.multiplicity is not None else None
        me_set = frozenset(request.match_existence) if request.match_existence is not None else None
        cond_none = request.condition == "none"

        partners = link_index.adjacency.get(start_eid, {})
        grouped_readings: list[tuple[int, int, list[EntityLinkReading]]] = []
        total_distinct_links = 0

        for partner_eid, (start_ord, stop_ord) in partners.items():
            _check_cancel(cancel_event)
            if partner_eid in avoid_eids:
                continue
            if target_eids is not None and partner_eid not in target_eids:
                continue
            passing_readings: list[EntityLinkReading] = []
            distinct_ordinals = 0
            for ord_ in range(start_ord, stop_ord):
                matched_any = False
                for reading in link_index.readings_from(ord_, start_eid):
                    if cond_none and reading.condition is not None:
                        continue
                    if mult_set is not None and reading.multiplicity not in mult_set:
                        continue
                    if me_set is not None and reading.match_existence not in me_set:
                        continue
                    passing_readings.append(reading)
                    matched_any = True
                if matched_any:
                    distinct_ordinals += 1
            if distinct_ordinals > 0:
                grouped_readings.append((partner_eid, distinct_ordinals, passing_readings))
                total_distinct_links += distinct_ordinals

        threshold = self.entity_link_threshold
        common = dict(
            snapshot=self.snapshot_info(),
            identity_id=identity.identity_id,
            name=identity.name,
            detail=request.detail,
            related_entity_count=len(grouped_readings),
            link_count=total_distinct_links,
            threshold=threshold,
        )
        if request.detail == "standard" and total_distinct_links > threshold:
            return EntityLinksResponse(
                **common,
                detail_omitted=True,
                summary=[
                    (link_index.identity_of(partner_eid).identity_id, count)
                    for partner_eid, count, _ in grouped_readings
                ],
            )

        include_pivots = request.detail == "full"
        groups = []
        for partner_eid, count, readings in grouped_readings:
            _check_cancel(cancel_event)
            groups.append(
                EntityLinkGroup(
                    identity_id=link_index.identity_of(partner_eid).identity_id,
                    name=link_index.identity_of(partner_eid).name,
                    link_count=count,
                    links=[
                        self._link_reading_item(reading, include_pivots=include_pivots)
                        for reading in readings
                    ],
                )
            )
        return EntityLinksResponse(
            **common,
            detail_omitted=False,
            groups=groups,
        )

    def find_paths(
        self,
        request: FindPathsRequest,
        cancel_event: Event | None = None,
    ) -> FindPathsResponse:
        for ident in (
            request.source_identity_id,
            request.target_identity_id,
            *request.via_identity_ids,
            *request.avoid_identity_ids,
        ):
            self._identity(ident)

        cancelled = cancel_event.is_set if cancel_event is not None else (lambda: False)
        link_index = self.index.entity_link_index
        query = entity_paths.PathsQuery(
            source=link_index.entity_id_of(request.source_identity_id),
            target=link_index.entity_id_of(request.target_identity_id),
            max_links=request.max_links,
            via=tuple(link_index.entity_id_of(v) for v in request.via_identity_ids),
            flt=entity_paths.LinkFilter(
                multiplicity=(
                    frozenset(request.multiplicity) if request.multiplicity is not None else None
                ),
                match_existence=(
                    frozenset(request.match_existence)
                    if request.match_existence is not None
                    else None
                ),
                condition_none=request.condition == "none",
                converging=request.order == "converging",
                avoid=frozenset(link_index.entity_id_of(a) for a in request.avoid_identity_ids),
            ),
            self_links=request.self_links,
        )
        outcome = entity_paths.search_paths(link_index, query, cancelled)
        grouped, tie_group_count = entity_paths.assign_tie_groups(outcome.results)
        page = grouped[: request.limit]

        distinct_ordinals = {
            sl.reading.ordinal
            for _, route in page
            for step in route.steps
            for sl in step.links
        }
        links_omitted = len(distinct_ordinals) > self.path_link_threshold

        report_data = entity_paths.paths_filter_report(link_index, query, cancelled)
        relax_data = entity_paths.paths_relaxations(
            link_index, query, len(outcome.results), cancelled
        )

        entity_ids_referenced: set[int] = {query.source, query.target, *query.via}
        for _, route in page:
            entity_ids_referenced.update(route.entities)
        for eid, _ in report_data.through:
            entity_ids_referenced.add(eid)

        return FindPathsResponse(
            snapshot=self.snapshot_info(),
            source_identity_id=request.source_identity_id,
            target_identity_id=request.target_identity_id,
            total=len(outcome.results),
            total_is_lower_bound=outcome.lower_bound,
            tie_group_count=tie_group_count,
            link_threshold=self.path_link_threshold,
            distinct_link_count=len(distinct_ordinals),
            links_omitted=links_omitted,
            entity_names=self._entity_names_map(entity_ids_referenced),
            results=[
                PathRouteResult(
                    rank=idx,
                    tie_group=tie_group,
                    entities=[link_index.identity_of(e).identity_id for e in route.entities],
                    steps=[
                        self._path_step(step, omit_links=links_omitted) for step in route.steps
                    ],
                )
                for idx, (tie_group, route) in enumerate(page, start=1)
            ],
            filter_report=PathFilterReport(
                unfiltered_total=report_data.unfiltered.total,
                unfiltered_is_lower_bound=report_data.unfiltered.lower_bound,
                by_links={str(k): v for k, v in report_data.by_links.items()},
                fewer_links_total=report_data.fewer_links_total,
                to_one_total=report_data.to_one.total,
                to_one_is_lower_bound=report_data.to_one.lower_bound,
                from_one_total=report_data.from_one.total,
                from_one_is_lower_bound=report_data.from_one.lower_bound,
                converging_total=report_data.converging.total,
                converging_is_lower_bound=report_data.converging.lower_bound,
                always_match_total=report_data.always_match.total,
                always_match_is_lower_bound=report_data.always_match.lower_bound,
                unconditional_total=report_data.unconditional.total,
                unconditional_is_lower_bound=report_data.unconditional.lower_bound,
                through_entities=[
                    ThroughEntity(
                        identity_id=link_index.identity_of(eid).identity_id,
                        name=link_index.identity_of(eid).name,
                        path_count=count,
                    )
                    for eid, count in report_data.through
                ],
            ),
            relaxations=[
                PathRelaxation(
                    method=r.method,
                    change=r.change,
                    total=r.total,
                    total_is_lower_bound=r.total_is_lower_bound,
                )
                for r in relax_data
            ],
        )

    def find_independent_routes(
        self,
        request: FindIndependentRoutesRequest,
        cancel_event: Event | None = None,
    ) -> FindIndependentRoutesResponse:
        for ident in (
            request.source_identity_id,
            request.target_identity_id,
            *request.participant_identity_ids,
            *request.avoid_identity_ids,
        ):
            self._identity(ident)

        cancelled = cancel_event.is_set if cancel_event is not None else (lambda: False)
        link_index = self.index.entity_link_index
        query = entity_paths.IndependentRoutesQuery(
            source=link_index.entity_id_of(request.source_identity_id),
            target=link_index.entity_id_of(request.target_identity_id),
            participants=tuple(link_index.entity_id_of(p) for p in request.participant_identity_ids),
            max_links=request.max_links,
            flt=entity_paths.LinkFilter(
                multiplicity=(
                    frozenset(request.multiplicity) if request.multiplicity is not None else None
                ),
                match_existence=(
                    frozenset(request.match_existence)
                    if request.match_existence is not None
                    else None
                ),
                condition_none=request.condition == "none",
                converging=request.order == "converging",
                avoid=frozenset(link_index.entity_id_of(a) for a in request.avoid_identity_ids),
            ),
            self_links=request.self_links,
        )
        outcome = entity_paths.search_independent_routes(link_index, query, cancelled)
        grouped, tie_group_count = entity_paths.assign_tie_groups(outcome.results)
        page = grouped[: request.limit]

        distinct_ordinals = {
            sl.reading.ordinal
            for _, item in page
            for leg in item.legs
            for step in leg.steps
            for sl in step.links
        }
        links_omitted = len(distinct_ordinals) > self.path_link_threshold

        report_data = entity_paths.independent_routes_filter_report(link_index, query, cancelled)
        relax_data = entity_paths.independent_routes_relaxations(
            link_index, query, len(outcome.results), cancelled
        )

        entity_ids_referenced: set[int] = {query.source, query.target, *query.participants}
        for _, item in page:
            for leg in item.legs:
                entity_ids_referenced.update(leg.entities)

        return FindIndependentRoutesResponse(
            snapshot=self.snapshot_info(),
            source_identity_id=request.source_identity_id,
            target_identity_id=request.target_identity_id,
            total=len(outcome.results),
            total_is_lower_bound=outcome.lower_bound,
            tie_group_count=tie_group_count,
            link_threshold=self.path_link_threshold,
            distinct_link_count=len(distinct_ordinals),
            links_omitted=links_omitted,
            entity_names=self._entity_names_map(entity_ids_referenced),
            results=[
                IndependentRoutesResult(
                    rank=idx,
                    tie_group=tie_group,
                    distinct_pair_count=item.distinct_pair_count,
                    alternative_leg_sets=item.alternative_leg_sets,
                    legs=[
                        RouteLeg(
                            participant_identity_id=link_index.identity_of(
                                leg.participant_entity_id
                            ).identity_id,
                            entities=[
                                link_index.identity_of(e).identity_id for e in leg.entities
                            ],
                            steps=[
                                self._path_step(step, omit_links=links_omitted)
                                for step in leg.steps
                            ],
                        )
                        for leg in item.legs
                    ],
                )
                for idx, (tie_group, item) in enumerate(page, start=1)
            ],
            filter_report=IndependentRoutesFilterReport(
                unfiltered_total=report_data.unfiltered.total,
                unfiltered_is_lower_bound=report_data.unfiltered.lower_bound,
                to_one_total=report_data.to_one.total,
                to_one_is_lower_bound=report_data.to_one.lower_bound,
                from_one_total=report_data.from_one.total,
                from_one_is_lower_bound=report_data.from_one.lower_bound,
                converging_total=report_data.converging.total,
                converging_is_lower_bound=report_data.converging.lower_bound,
                always_match_total=report_data.always_match.total,
                always_match_is_lower_bound=report_data.always_match.lower_bound,
                unconditional_total=report_data.unconditional.total,
                unconditional_is_lower_bound=report_data.unconditional.lower_bound,
                leg_counts={
                    link_index.identity_of(eid).identity_id: cnt
                    for eid, cnt in report_data.leg_counts.items()
                },
            ),
            relaxations=[
                PathRelaxation(
                    method=r.method,
                    change=r.change,
                    total=r.total,
                    total_is_lower_bound=r.total_is_lower_bound,
                )
                for r in relax_data
            ],
        )

    def find_connecting_subgraphs(
        self,
        request: FindConnectingSubgraphsRequest,
        cancel_event: Event | None = None,
    ) -> FindConnectingSubgraphsResponse:
        for ident in (
            request.source_identity_id,
            request.target_identity_id,
            *request.participant_identity_ids,
            *request.avoid_identity_ids,
        ):
            self._identity(ident)

        cancelled = cancel_event.is_set if cancel_event is not None else (lambda: False)
        link_index = self.index.entity_link_index
        query = entity_paths.ConnectingSubgraphsQuery(
            source=link_index.entity_id_of(request.source_identity_id),
            target=link_index.entity_id_of(request.target_identity_id),
            participants=tuple(link_index.entity_id_of(p) for p in request.participant_identity_ids),
            k_unnamed=request.k_unnamed,
            multiplicity=(
                frozenset(request.multiplicity) if request.multiplicity is not None else None
            ),
            condition_none=request.condition == "none",
            avoid=frozenset(link_index.entity_id_of(a) for a in request.avoid_identity_ids),
        )
        outcome = entity_paths.search_connecting_subgraphs(link_index, query, cancelled)
        grouped, tie_group_count = entity_paths.assign_tie_groups(outcome.results)
        page = grouped[: request.limit]

        distinct_ordinals = {
            sl.reading.ordinal
            for _, item in page
            for pair in item.pairs
            for sl in pair.links
        }
        links_omitted = len(distinct_ordinals) > self.path_link_threshold

        report_data = entity_paths.connecting_subgraphs_filter_report(link_index, query, cancelled)
        relax_data = entity_paths.connecting_subgraphs_relaxations(
            link_index, query, len(outcome.results), cancelled
        )

        entity_ids_referenced: set[int] = {query.source, query.target, *query.participants}
        for _, item in page:
            entity_ids_referenced.update(item.entities)

        return FindConnectingSubgraphsResponse(
            snapshot=self.snapshot_info(),
            source_identity_id=request.source_identity_id,
            target_identity_id=request.target_identity_id,
            total=len(outcome.results),
            total_is_lower_bound=outcome.lower_bound,
            tie_group_count=tie_group_count,
            link_threshold=self.path_link_threshold,
            distinct_link_count=len(distinct_ordinals),
            links_omitted=links_omitted,
            entity_names=self._entity_names_map(entity_ids_referenced),
            results=[
                ConnectingSubgraphResult(
                    rank=idx,
                    tie_group=tie_group,
                    entities=[link_index.identity_of(e).identity_id for e in item.entities],
                    unnamed_identity_ids=[
                        link_index.identity_of(e).identity_id for e in item.unnamed
                    ],
                    pairs=[
                        SubgraphPair(
                            endpoints=(
                                link_index.identity_of(pair.endpoint_a).identity_id,
                                link_index.identity_of(pair.endpoint_b).identity_id,
                            ),
                            link_count=pair.link_count,
                            excluded_link_count=pair.excluded_link_count,
                            links=(
                                None
                                if links_omitted
                                else [self._step_link(sl) for sl in pair.links]
                            ),
                        )
                        for pair in item.pairs
                    ],
                )
                for idx, (tie_group, item) in enumerate(page, start=1)
            ],
            filter_report=ConnectingSubgraphsFilterReport(
                unfiltered_total=report_data.unfiltered.total,
                unfiltered_is_lower_bound=report_data.unfiltered.lower_bound,
                unconditional_total=report_data.unconditional.total,
                unconditional_is_lower_bound=report_data.unconditional.lower_bound,
            ),
            relaxations=[
                PathRelaxation(
                    method=r.method,
                    change=r.change,
                    total=r.total,
                    total_is_lower_bound=r.total_is_lower_bound,
                )
                for r in relax_data
            ],
        )

    # ---- Hydration & lookup helpers --------------------------------------------------------------

    def _entity_names_map(self, entity_ids: set[int]) -> dict[str, str]:
        link_index = self.index.entity_link_index
        return {
            link_index.identity_of(eid).identity_id: link_index.identity_of(eid).name
            for eid in sorted(entity_ids)
        }

    def _link_reading_item(
        self,
        reading: EntityLinkReading,
        *,
        include_pivots: bool,
    ) -> EntityLinkReadingItem:
        pivots: list[HydratedPivot] | None = None
        if include_pivots:
            memberships = self.index.memberships
            pivots = []
            for def_a, def_b in reading.pivot_ordinals:
                from_ord, to_ord = (def_a, def_b) if reading.reading == "forward" else (def_b, def_a)
                pivots.append(
                    HydratedPivot(
                        node_id=memberships.node_id_by_ordinal(from_ord),
                        from_definition=PivotDefinitionRef(
                            id=memberships.definition_id_by_ordinal(from_ord),
                            dataset_columns=list(memberships.column_names_by_ordinal(from_ord)),
                        ),
                        to_definition=PivotDefinitionRef(
                            id=memberships.definition_id_by_ordinal(to_ord),
                            dataset_columns=list(memberships.column_names_by_ordinal(to_ord)),
                        ),
                    )
                )
        return EntityLinkReadingItem(
            entity_link_id=reading.entity_link_id,
            reading=reading.reading,
            relation=reading.relation,
            reversed_relation=reading.reversed_relation,
            condition=reading.condition,
            from_label=reading.from_label,
            to_label=reading.to_label,
            multiplicity=reading.multiplicity,
            match_existence=reading.match_existence,
            reverse_match_existence=reading.reverse_match_existence,
            unknown_fields=reading.unknown_fields(),
            pivots=pivots,
        )

    def _step_link(self, sl: entity_paths.StepLinkResult) -> StepLink:
        r = sl.reading
        return StepLink(
            entity_link_id=r.entity_link_id,
            reading=r.reading,
            relation=r.relation,
            reversed_relation=r.reversed_relation,
            condition=r.condition,
            from_label=r.from_label,
            to_label=r.to_label,
            multiplicity=r.multiplicity,
            match_existence=r.match_existence,
            reverse_match_existence=r.reverse_match_existence,
            unknown_fields=r.unknown_fields(),
            is_best=sl.is_best,
            phase=sl.phase,
        )

    def _path_step(
        self,
        step: entity_paths.StepResult,
        *,
        omit_links: bool,
    ) -> PathStep:
        link_index = self.index.entity_link_index
        return PathStep(
            from_identity_id=link_index.identity_of(step.from_entity_id).identity_id,
            to_identity_id=link_index.identity_of(step.to_entity_id).identity_id,
            link_count=step.link_count,
            excluded_link_count=step.excluded_link_count,
            links=None if omit_links else [self._step_link(sl) for sl in step.links],
        )

    def _identity(self, identity_id: str) -> LogicalIdentity:
        try:
            return self.index.identities[identity_id]
        except KeyError as error:
            raise KeyError(f"unknown identity {identity_id}") from error

    def _node(self, node_id: str) -> DatasetNode:
        try:
            return self.index.nodes[node_id]
        except KeyError as error:
            raise KeyError(f"unknown dataset {node_id}") from error

    def _edge(self, edge_id: str) -> JoinRelationship:
        canonical = ids.canonical_edge_id(edge_id)
        if canonical is None:
            raise KeyError(f"unknown relationship {edge_id}")
        try:
            return self.index.memberships.relationship(canonical)
        except KeyError as error:
            raise KeyError(f"unknown relationship {edge_id}") from error

    def _dataset_record(self, node_id: str, detail: Detail) -> dict[str, Any]:
        """One dataset as the navigation record at ``detail``, without response-only fields."""
        view = View.resolve(detail)
        return pick(self._dataset_field_values(node_id, view), view.record_fields())

    def _dataset_collection(self, node_ids: list[str], response_format: ResponseFormat) -> Any:
        records = [self._dataset_record(node_id, "standard") for node_id in node_ids]
        return collection(records, list(View.resolve("standard").record_fields()), response_format)

    def _edge_from(
        self,
        relationship: JoinRelationship,
        node_id: str,
        columns: list[str] | None,
    ) -> DirectedEdge:
        wanted = frozenset(columns) if columns is not None else None
        ends = [
            endpoint
            for endpoint in (relationship.endpoint_a, relationship.endpoint_b)
            if endpoint.node_id == node_id
            and (wanted is None or frozenset(endpoint.dataset_columns) == wanted)
        ]
        if not ends:
            raise ValueError(
                f"{node_id!r} {columns or ''} is not an endpoint of edge {relationship.edge_id!r}"
            )
        if len(ends) > 1:
            raise ValueError(
                f"both endpoints of {relationship.edge_id!r} lie on {node_id!r}; name from_dataset_columns"
            )
        return directed_edge_from(relationship, ends[0].identity_key())

    def _edge_array(self, edge: DirectedEdge, view: View) -> list[Any]:
        """One directed edge as an array of ``view.edge`` positions (system design 2.4.1)."""
        values = {
            "edge": (
                f"{definition_label(edge.source.node_id, edge.source.dataset_columns)} -> "
                f"{definition_label(edge.target.node_id, edge.target.dataset_columns)}"
            ),
            "identity_id": edge.source.identity_id,
            "multiplicity": edge.outgoing.multiplicity.value,
            "match_existence": edge.outgoing.match_existence.value,
            "reverse_multiplicity": edge.reverse.multiplicity.value,
            "reverse_match_existence": edge.reverse.match_existence.value,
            "from_description": lambda: self._role_description(edge.source),
            "to_description": lambda: self._role_description(edge.target),
            "annotation": lambda: self._annotation(edge.edge_id),
            "edge_id": edge.edge_id,
        }
        return [
            value() if callable(value) else value
            for value in (values[field] for field in view.edge)
        ]

    def _annotation(self, edge_id: str) -> dict[str, Any] | None:
        annotation = self.index.annotations.get(edge_id)
        return annotation.model_dump(mode="json") if annotation else None

    def _role_description(self, endpoint: Any) -> str | None:
        node = self._node(endpoint.node_id)
        definition = self.index.definitions[endpoint.identity_key()]
        return definition.role_description(node.columns)

    def _dataset_values(
        self,
        node_id: str,
        distance: int | None,
        groups: list[EdgeGroup] | None,
        view: View,
        check_cancelled: Callable[[], None] | None = None,
    ) -> dict[str, Any]:
        if check_cancelled is not None:
            check_cancelled()
        values = self._dataset_field_values(node_id, view) | {"distance": distance}
        record = pick(values, view.dataset_fields(distance=distance is not None))
        if groups is not None:
            record["edge_groups"] = self._edge_groups(groups, view, check_cancelled)
        return record

    def _dataset_field_values(self, node_id: str, view: View) -> dict[str, Any]:
        node = self._node(node_id)
        accessor = node.accessor.model_dump(mode="json")
        values: dict[str, Any] = {
            "node_id": node_id,
            "qualified_name": node.qualified_name,
            "distance": None,
            "edge_count": len(self.index.directed_edges.get(node_id, ())),
            "description": node.description,
            "accessor.kind": accessor["kind"],
            "accessor.endpoint": accessor["endpoint"],
            "accessor.labels": accessor["labels"],
            "accessor.properties": accessor["properties"],
            "grain": _serialized_grain(node),
            "unknown_fields": node.unknown_fields(),
        }
        if "columns" in view.dataset:
            base_ord = self.index.snapshot.column_base_ordinal(node_id)
            values["columns"] = [
                {
                    "id": ids.format_id(ids.COLUMN, base_ord + pos),
                    "name": column.name,
                    "description": column.description,
                }
                for pos, column in enumerate(node.columns)
            ]
        if "entity_definitions" in view.dataset:
            values["entity_definitions"] = [
                pick(self._definition_payload_by_ordinal(def_ord), view.entity_definition)
                for def_ord in self.index.memberships.node_ordinals(node_id)
            ]
        return values

    def _definition_payload_by_ordinal(self, ordinal: int) -> dict[str, Any]:
        memberships = self.index.memberships
        definition = memberships.definition_by_ordinal(ordinal)
        return {
            "id": memberships.definition_id_by_ordinal(ordinal),
            "identity_id": definition.identity_id,
            "dataset_columns": list(memberships.column_names_by_ordinal(ordinal)),
            "expression": definition.expression,
            "entity_universe": definition.entity_universe.value,
            "unique": _claim_value(definition.unique),
            "total": _claim_value(definition.total),
            "conforms": _claim_value(definition.conforms),
            "unknown_fields": definition.unknown_fields(),
        }

    def _edge_groups(
        self,
        groups: list[EdgeGroup],
        view: View,
        check_cancelled: Callable[[], None] | None = None,
    ) -> list[dict[str, Any]]:
        """Edge groups by ascending logical entity ID, definitions in ascending ``D<n>`` order."""
        by_identity: dict[str, list[dict[str, Any]]] = {}
        for group in groups:
            if check_cancelled is not None:
                check_cancelled()
            edges_out = []
            for edge in group.edges:
                if check_cancelled is not None:
                    check_cancelled()
                edges_out.append(self._edge_array(edge, view))
            by_identity.setdefault(group.source.identity_id, []).append(
                {
                    "id": self.index.memberships.definition_id_by_ordinal(group.source_ordinal),
                    "dataset_columns": list(group.source.dataset_columns),
                    "edge_count": group.edge_count,
                    "edges": edges_out,
                }
            )
        return [
            {"identity_id": identity_id, "entity_definitions": by_identity[identity_id]}
            for identity_id in sorted(by_identity)
        ]

    def _present(
        self,
        datasets: list[dict[str, Any]],
        view: View,
        response_format: ResponseFormat,
        check_cancelled: Callable[[], None] | None = None,
    ) -> dict[str, Any]:
        if check_cancelled is not None:
            check_cancelled()
        common = {"edge_fields": list(view.edge)}
        if response_format == "records":
            return {**common, "datasets": datasets}
        nested = ("edge_groups", "columns", "entity_definitions")
        fields = [f for f in view.dataset_fields(distance=True) if f not in nested]
        tables: dict[str, Any] = {
            "datasets": to_table(
                [{k: v for k, v in record.items() if k not in nested} for record in datasets],
                fields,
            ),
        }
        if check_cancelled is not None:
            check_cancelled()
        if any("edge_groups" in record for record in datasets):
            tables["edge_groups"] = [
                {"node_id": record["node_id"], **group}
                for record in datasets
                for group in record.get("edge_groups", ())
            ]
        if "columns" in view.dataset:
            if check_cancelled is not None:
                check_cancelled()
            tables["columns"] = to_table(
                [{"node_id": r["node_id"], **c} for r in datasets for c in r["columns"]],
                _id_first(COLUMN_FIELDS),
            )
        if "entity_definitions" in view.dataset:
            if check_cancelled is not None:
                check_cancelled()
            tables["entity_definitions"] = to_table(
                [{"node_id": r["node_id"], **d} for r in datasets for d in r["entity_definitions"]],
                _id_first(view.entity_definition),
            )
        return {**common, **tables}


class _GraphObjects:
    """Relationships and datasets a response references, each listed once by its ID."""

    def __init__(self, service: GraphReadService, response_format: ResponseFormat) -> None:
        self.service = service
        self.response_format = response_format
        self._relationships: dict[str, dict[str, Any]] = {}
        self._def_ordinals: dict[str, set[int]] = defaultdict(set)

    def add_relationship(self, edge: JoinRelationship) -> dict[str, Any]:
        record = self._relationships.get(edge.edge_id)
        if record is None:
            annotation = self.service.index.annotations.get(edge.edge_id)
            record = {
                "edge_id": edge.edge_id,
                "identity_id": edge.endpoint_a.identity_id,
                "endpoint_a": {
                    "node_id": edge.endpoint_a.node_id,
                    "dataset_columns": list(edge.endpoint_a.dataset_columns),
                },
                "endpoint_b": {
                    "node_id": edge.endpoint_b.node_id,
                    "dataset_columns": list(edge.endpoint_b.dataset_columns),
                },
                "a_to_b": edge.a_to_b.model_dump(mode="json"),
                "b_to_a": edge.b_to_a.model_dump(mode="json"),
                "unknown_fields": edge.unknown_fields(),
                "annotation": annotation.model_dump(mode="json") if annotation else None,
            }
            self._relationships[edge.edge_id] = record
            memberships = self.service.index.memberships
            for endpoint in (edge.endpoint_a, edge.endpoint_b):
                ord_ = memberships.ordinals[endpoint.identity_key()]
                self._def_ordinals[endpoint.node_id].add(ord_)
        return record

    def datasets(self) -> Any:
        return self.service._dataset_collection(sorted(self._def_ordinals), self.response_format)

    def entity_definitions(self) -> Any:
        records = [
            {
                "node_id": node_id,
                **self.service._definition_payload_by_ordinal(ord_),
            }
            for node_id in sorted(self._def_ordinals)
            for ord_ in sorted(self._def_ordinals[node_id])
        ]
        return collection(records, DEFINITION_HEADER, self.response_format)


def _claim_value(value: object) -> object:
    return value.value if hasattr(value, "value") else value


def _serialized_grain(node: DatasetNode) -> dict[str, Any] | str:
    if isinstance(node.grain, DatasetGrain):
        return {
            "columns": node.grain_column_names() or [],
            "description": node.grain.description,
        }
    return node.grain.value


def _id_first(fields: tuple[str, ...]) -> list[str]:
    return ["id", "node_id", *(field for field in fields if field != "id")]


def _column_matches(name: str, wanted_names: set[str], needle: str | None) -> bool:
    if wanted_names and name in wanted_names:
        return True
    if needle is not None and needle in name.casefold():
        return True
    return False
