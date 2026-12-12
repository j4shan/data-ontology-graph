"""Path search over certified, stated entity links (`EntityLinkIndex`, system design 2.3.6–2.3.7).

Three dedicated search routines operate directly on integer ``entity_id``s (``1..E`` in ascending
``identity_id`` order) and normalized ``L<n>`` link records:

- ``search_paths``: simple routes from ``source`` to ``target`` optionally visiting 0–3 ``via``
  entities in any order, using unified best-first A* search with reverse-BFS step-distance pruning.
- ``search_independent_routes``: separate legs through each of 2–3 ``participants`` (each leg
  avoiding the other participants), combining best-first leg streams with the exact exclusive-edge
  stopping bound ``distinct_pairs >= len(leg) + 2*(k - 1)`` and merging identical pair-link sets.
- ``search_connecting_subgraphs``: undirected connected induced subgraphs holding ``source``,
  ``target``, 1–3 ``participants``, and up to ``k_unnamed`` (0–2) bridge entities.

Ranking uses link claims and conditions only (never pivots or datasets). Cancellation raises
``RequestCancelledError`` immediately and never returns partial results.
"""

from __future__ import annotations

import heapq
import itertools
from collections import Counter, deque
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from typing import Any, Literal

from data_ontology_graph.model.entity_relationship import (
    EntityLinkIndex,
    EntityLinkReading,
)
from data_ontology_graph.model.enums import MatchExistence, Multiplicity


SCAN_CAP = 20_000
"""Maximum kept results per search before a count is reported as a lower bound."""
WORK_CAP = 200_000
"""Maximum priority-queue pops or candidate evaluations per search before stopping with a lower bound."""
RELAXATION_SWEEP_WORK_CAP = 800_000
"""Aggregate work budget across all relaxation searches for one request."""
RELAXATION_CAP = 1_000
"""Minimum count cap for within-method relaxations and cap for cross-method relaxations."""
MAX_PATH_LINKS = 6
"""Maximum steps allowed in ``find_paths`` / ``find_independent_routes``."""
THROUGH_LIMIT = 10
"""Maximum intermediate entities reported in ``find_paths`` filter_report.through_entities."""

TO_ONE = frozenset({Multiplicity.MANY_TO_ONE, Multiplicity.ONE_TO_ONE})
FROM_ONE = frozenset({Multiplicity.ONE_TO_MANY, Multiplicity.ONE_TO_ONE})
CONVERGING = TO_ONE | FROM_ONE

ConvergingPhase = Literal["to_one", "from_one", "either"]
Cancelled = Callable[[], bool]


class RequestCancelledError(InterruptedError):
    """Raised when a cooperative cancellation event is set during graph computation."""


def _never_cancelled() -> bool:
    return False


def _check_cancelled(cancelled: Cancelled) -> None:
    if cancelled():
        raise RequestCancelledError("graph navigation request cancelled")


def multiplicity_class(mult: Multiplicity) -> int:
    """Ranking class for multiplicity (0 = 1:1/many:1/1:many, 1 = many:many, 2 = unknown)."""
    if mult in CONVERGING:
        return 0
    if mult is Multiplicity.MANY_TO_MANY:
        return 1
    return 2


def is_symmetric_multiplicities(mults: frozenset[Multiplicity] | None) -> bool:
    """Whether a multiplicity filter reads identically in both directions."""
    if mults is None:
        return True
    return (Multiplicity.ONE_TO_MANY in mults) == (Multiplicity.MANY_TO_ONE in mults)


def reading_score(reading: EntityLinkReading) -> tuple[int, int, int, int]:
    """Single-link ranking tuple ``(mult_class, has_condition, link_ordinal, reading_rank)``."""
    return (
        multiplicity_class(reading.multiplicity),
        1 if reading.condition is not None else 0,
        reading.ordinal,
        0 if reading.reading == "forward" else 1,
    )


class _WorkBudget:
    """Shared work-unit budget threaded across a search or multi-search relaxation sweep."""

    __slots__ = ("limit", "remaining")

    def __init__(self, limit: int = RELAXATION_SWEEP_WORK_CAP) -> None:
        self.limit = max(0, limit)
        self.remaining = self.limit

    @property
    def used(self) -> int:
        return self.limit - self.remaining

    def sub_cap(self, per_search: int = WORK_CAP) -> int:
        return min(per_search, max(0, self.remaining))

    def consume(self, used: int) -> None:
        self.remaining = max(0, self.remaining - used)


# ---- Query dataclasses ---------------------------------------------------------------------------


@dataclass(slots=True, frozen=True)
class LinkFilter:
    multiplicity: frozenset[Multiplicity] | None = None
    match_existence: frozenset[MatchExistence] | None = None
    condition_none: bool = False
    converging: bool = False
    avoid: frozenset[int] = frozenset()


@dataclass(slots=True, frozen=True)
class PathsQuery:
    source: int
    target: int
    max_links: int = 2
    via: tuple[int, ...] = ()
    flt: LinkFilter = LinkFilter()
    self_links: bool = False


@dataclass(slots=True, frozen=True)
class IndependentRoutesQuery:
    source: int
    target: int
    participants: tuple[int, ...]
    max_links: int = 2
    flt: LinkFilter = LinkFilter()
    self_links: bool = False


@dataclass(slots=True, frozen=True)
class ConnectingSubgraphsQuery:
    source: int
    target: int
    participants: tuple[int, ...]
    k_unnamed: int = 0
    multiplicity: frozenset[Multiplicity] | None = None
    condition_none: bool = False
    avoid: frozenset[int] = frozenset()


# ---- Materialized result dataclasses -------------------------------------------------------------


@dataclass(slots=True, frozen=True)
class StepLinkResult:
    reading: EntityLinkReading
    is_best: bool
    phase: ConvergingPhase | None = None


@dataclass(slots=True, frozen=True)
class StepResult:
    from_entity_id: int
    to_entity_id: int
    link_count: int
    excluded_link_count: int
    links: tuple[StepLinkResult, ...]


@dataclass(slots=True, frozen=True)
class RouteResult:
    entities: tuple[int, ...]
    key: tuple[int, int, int, int]
    steps: tuple[StepResult, ...]


@dataclass(slots=True, frozen=True)
class LegResult:
    participant_entity_id: int
    entities: tuple[int, ...]
    steps: tuple[StepResult, ...]


@dataclass(slots=True, frozen=True)
class IndependentRouteResult:
    distinct_pair_count: int
    alternative_leg_sets: int
    key: tuple[int, int, int, int, int]
    order_key: tuple[tuple[int, ...], ...]
    legs: tuple[LegResult, ...]


@dataclass(slots=True, frozen=True)
class SubgraphPairResult:
    endpoint_a: int
    endpoint_b: int
    link_count: int
    excluded_link_count: int
    links: tuple[StepLinkResult, ...]


@dataclass(slots=True, frozen=True)
class ConnectingSubgraphResult:
    entities: tuple[int, ...]
    unnamed: tuple[int, ...]
    key: tuple[int, int, int, int, int]
    pairs: tuple[SubgraphPairResult, ...]


@dataclass(slots=True, frozen=True)
class Count:
    total: int
    lower_bound: bool


@dataclass(slots=True, frozen=True)
class PathsSearchOutcome:
    results: list[RouteResult]
    lower_bound: bool
    work_used: int = 0


@dataclass(slots=True, frozen=True)
class IndependentRoutesOutcome:
    results: list[IndependentRouteResult]
    lower_bound: bool
    work_used: int = 0


@dataclass(slots=True, frozen=True)
class ConnectingSubgraphsOutcome:
    results: list[ConnectingSubgraphResult]
    lower_bound: bool
    work_used: int = 0


@dataclass(slots=True, frozen=True)
class PathsFilterReportData:
    unfiltered: Count
    by_links: dict[int, int]
    fewer_links_total: int
    to_one: Count
    from_one: Count
    converging: Count
    always_match: Count
    unconditional: Count
    through: list[tuple[int, int]]


@dataclass(slots=True, frozen=True)
class IndependentRoutesFilterReportData:
    unfiltered: Count
    to_one: Count
    from_one: Count
    converging: Count
    always_match: Count
    unconditional: Count
    leg_counts: dict[int, int]


@dataclass(slots=True, frozen=True)
class ConnectingSubgraphsFilterReportData:
    unfiltered: Count
    unconditional: Count


@dataclass(slots=True, frozen=True)
class RelaxationOutcome:
    method: str | None
    change: dict[str, Any]
    total: int
    total_is_lower_bound: bool


# ---- Filtered view over EntityLinkIndex ----------------------------------------------------------


@dataclass(slots=True, frozen=True)
class _StepSpec:
    total_links: int
    readings: tuple[EntityLinkReading, ...]
    best_cost: tuple[int, int, int]
    to_one_cond: int | None
    from_one_cond: int | None


def _reading_matches(reading: EntityLinkReading, flt: LinkFilter) -> bool:
    if flt.condition_none and reading.condition is not None:
        return False
    if flt.multiplicity is not None and reading.multiplicity not in flt.multiplicity:
        return False
    if flt.match_existence is not None and reading.match_existence not in flt.match_existence:
        return False
    if flt.converging and reading.multiplicity not in CONVERGING:
        return False
    return True


class _FilteredGraph:
    """Cached per-query filtered adjacency over ``EntityLinkIndex``."""

    def __init__(self, index: EntityLinkIndex, flt: LinkFilter) -> None:
        self.index = index
        self.flt = flt
        self._steps: dict[tuple[int, int], _StepSpec | None] = {}
        self._out: dict[int, tuple[int, ...]] = {}
        self._in: dict[int, tuple[int, ...]] = {}

    def step(self, u: int, v: int) -> _StepSpec | None:
        key = (u, v)
        if key in self._steps:
            return self._steps[key]
        if u in self.flt.avoid or v in self.flt.avoid:
            self._steps[key] = None
            return None
        span = self.index.link_range_for_pair(u, v)
        if span is None:
            self._steps[key] = None
            return None
        start, stop = span
        passing: list[EntityLinkReading] = []
        for ord_ in range(start, stop):
            for reading in self.index.readings_from(ord_, u):
                if _reading_matches(reading, self.flt):
                    passing.append(reading)
        if not passing:
            self._steps[key] = None
            return None

        best_r = min(passing, key=reading_score)
        mc = multiplicity_class(best_r.multiplicity)
        best_cost = (1 if mc == 2 else 0, 1 if mc == 1 else 0, 1 if best_r.condition is not None else 0)

        to_one_cond: int | None = None
        from_one_cond: int | None = None
        for r in passing:
            c = 1 if r.condition is not None else 0
            if r.multiplicity in TO_ONE:
                to_one_cond = c if to_one_cond is None else min(to_one_cond, c)
            if r.multiplicity in FROM_ONE:
                from_one_cond = c if from_one_cond is None else min(from_one_cond, c)

        spec = _StepSpec(
            total_links=stop - start,
            readings=tuple(passing),
            best_cost=best_cost,
            to_one_cond=to_one_cond,
            from_one_cond=from_one_cond,
        )
        self._steps[key] = spec
        return spec

    def out_neighbors(self, u: int) -> tuple[int, ...]:
        hit = self._out.get(u)
        if hit is not None:
            return hit
        if u in self.flt.avoid:
            self._out[u] = ()
            return ()
        partners = self.index.adjacency.get(u)
        if not partners:
            self._out[u] = ()
            return ()
        result = tuple(v for v in partners if v not in self.flt.avoid and self.step(u, v) is not None)
        self._out[u] = result
        return result

    def in_neighbors(self, v: int) -> tuple[int, ...]:
        hit = self._in.get(v)
        if hit is not None:
            return hit
        if v in self.flt.avoid:
            self._in[v] = ()
            return ()
        partners = self.index.adjacency.get(v)
        if not partners:
            self._in[v] = ()
            return ()
        result = tuple(u for u in partners if u not in self.flt.avoid and self.step(u, v) is not None)
        self._in[v] = result
        return result

    def reverse_bfs_distances(self, goal: int, max_depth: int) -> dict[int, int]:
        """Minimum directed steps from each entity to ``goal`` (ignoring self-loops)."""
        if goal in self.flt.avoid:
            return {}
        dist: dict[int, int] = {goal: 0}
        queue: deque[tuple[int, int]] = deque([(goal, 0)])
        while queue:
            cur, d = queue.popleft()
            if d >= max_depth:
                continue
            nd = d + 1
            for prev in self.in_neighbors(cur):
                if prev == cur or prev in dist:
                    continue
                dist[prev] = nd
                queue.append((prev, nd))
        return dist


# ---- Step materialization & converging forward/backward pass -------------------------------------


def _materialize_steps(
    graph: _FilteredGraph,
    entities: tuple[int, ...],
    *,
    converging: bool,
) -> tuple[StepResult, ...]:
    """Hydrate passing links per step, running the converging forward+backward pass when needed."""
    num_steps = len(entities) - 1
    specs = [graph.step(entities[i], entities[i + 1]) for i in range(num_steps)]
    assert all(s is not None for s in specs)
    typed_specs: list[_StepSpec] = [s for s in specs if s is not None]

    if not converging:
        out: list[StepResult] = []
        for i, spec in enumerate(typed_specs):
            best = min(spec.readings, key=reading_score)
            distinct_ords = {r.ordinal for r in spec.readings}
            links = tuple(
                StepLinkResult(reading=r, is_best=(r == best), phase=None)
                for r in spec.readings
            )
            out.append(
                StepResult(
                    from_entity_id=entities[i],
                    to_entity_id=entities[i + 1],
                    link_count=len(distinct_ords),
                    excluded_link_count=spec.total_links - len(distinct_ords),
                    links=links,
                )
            )
        return tuple(out)

    # Forward pass: which phases can enter step i
    can_enter_0 = [False] * (num_steps + 1)
    can_enter_1 = [False] * (num_steps + 1)
    can_enter_0[0] = True
    for i, spec in enumerate(typed_specs):
        has_0 = spec.to_one_cond is not None
        has_1 = spec.from_one_cond is not None
        can_enter_0[i + 1] = can_enter_0[i] and has_0
        can_enter_1[i + 1] = (can_enter_0[i] or can_enter_1[i]) and has_1

    # Backward pass: whether a valid suffix exists starting at step i in phase 0 or phase 1
    suffix_0 = [False] * (num_steps + 1)
    suffix_1 = [False] * (num_steps + 1)
    suffix_0[num_steps] = True
    suffix_1[num_steps] = True
    for i in range(num_steps - 1, -1, -1):
        spec = typed_specs[i]
        has_0 = spec.to_one_cond is not None
        has_1 = spec.from_one_cond is not None
        suffix_0[i] = (has_0 and suffix_0[i + 1]) or (has_1 and suffix_1[i + 1])
        suffix_1[i] = has_1 and suffix_1[i + 1]

    out = []
    for i, spec in enumerate(typed_specs):
        kept: list[tuple[EntityLinkReading, ConvergingPhase]] = []
        for r in spec.readings:
            fits_0 = (r.multiplicity in TO_ONE) and can_enter_0[i] and suffix_0[i + 1]
            fits_1 = (
                (r.multiplicity in FROM_ONE)
                and (can_enter_0[i] or can_enter_1[i])
                and suffix_1[i + 1]
            )
            if fits_0 and fits_1:
                kept.append((r, "either"))
            elif fits_0:
                kept.append((r, "to_one"))
            elif fits_1:
                kept.append((r, "from_one"))
        best_r = min((r for r, _ in kept), key=reading_score)
        distinct_ords = {r.ordinal for r, _ in kept}
        links = tuple(
            StepLinkResult(reading=r, is_best=(r == best_r), phase=phase)
            for r, phase in kept
        )
        out.append(
            StepResult(
                from_entity_id=entities[i],
                to_entity_id=entities[i + 1],
                link_count=len(distinct_ords),
                excluded_link_count=spec.total_links - len(distinct_ords),
                links=links,
            )
        )
    return tuple(out)


# ---- 1. find_paths (unified A* best-first stream) ------------------------------------------------


class _PathStream:
    """Lazy best-first A* stream of simple routes for one ``PathsQuery``."""

    def __init__(
        self,
        index: EntityLinkIndex,
        query: PathsQuery,
        cancelled: Cancelled,
        work_cap: int = WORK_CAP,
        budget: _WorkBudget | None = None,
    ) -> None:
        self.index = index
        self.query = query
        self.cancelled = cancelled
        self.work_cap = work_cap
        self.budget = budget
        self.graph = _FilteredGraph(index, query.flt)
        self.via = query.via
        self.via_index = {entity: idx for idx, entity in enumerate(query.via)}
        self.full_mask = (1 << len(query.via)) - 1
        self.pops = 0
        self.work_exhausted = False
        self.exhausted = False
        self._emitted: set[tuple[int, ...]] = set()
        self._heap: list[tuple[int, int, int, int, tuple[int, ...], int, int, bool]] = []
        self._h_cache: dict[tuple[int, int], int | None] = {}

        blocked_nodes = set(query.flt.avoid)
        if (
            query.source in blocked_nodes
            or query.target in blocked_nodes
            or any(v in blocked_nodes for v in query.via)
            or query.max_links < len(query.via) + 1
        ):
            self.exhausted = True
            return

        # Precompute reverse BFS distances to target and each via entity.
        self._dist_to: dict[int, dict[int, int]] = {
            query.target: self.graph.reverse_bfs_distances(query.target, query.max_links)
        }
        for v in query.via:
            self._dist_to[v] = self.graph.reverse_bfs_distances(v, query.max_links)

        h0 = self._heuristic(query.source, 0)
        if h0 is None or h0 > query.max_links:
            self.exhausted = True
            return

        heapq.heappush(self._heap, (h0, 0, 0, 0, (query.source,), 0, 0, False))

    def _heuristic(self, node: int, mask: int) -> int | None:
        key = (node, mask)
        if key in self._h_cache:
            return self._h_cache[key]
        if mask == self.full_mask:
            val = self._dist_to[self.query.target].get(node)
            self._h_cache[key] = val
            return val
        remaining = [v for i, v in enumerate(self.via) if not (mask & (1 << i))]
        best: int | None = None
        for perm in itertools.permutations(remaining):
            d = self._dist_to[perm[0]].get(node)
            if d is None:
                continue
            total = d
            ok = True
            for a, b in zip(perm, perm[1:]):
                seg = self._dist_to[b].get(a)
                if seg is None:
                    ok = False
                    break
                total += seg
            if not ok:
                continue
            last = self._dist_to[self.query.target].get(perm[-1])
            if last is None:
                continue
            total += last
            if best is None or total < best:
                best = total
        self._h_cache[key] = best
        return best

    def min_next_steps(self) -> int | None:
        if not self._heap:
            return None
        return self._heap[0][0]

    def __iter__(self) -> Iterator[RouteResult]:
        return self

    def __next__(self) -> RouteResult:
        query = self.query
        graph = self.graph
        full_mask = self.full_mask
        via_index = self.via_index
        converging = query.flt.converging
        target = query.target
        max_links = query.max_links

        while self._heap:
            if (self.pops & 63) == 0:
                _check_cancelled(self.cancelled)
            if self.pops >= self.work_cap or (
                self.budget is not None and self.budget.remaining <= 0
            ):
                self.work_exhausted = True
                self.exhausted = True
                raise StopIteration
            self.pops += 1
            if self.budget is not None:
                self.budget.consume(1)

            f_steps, unk, m2m, cond, entities, phase, mask, self_used = heapq.heappop(self._heap)
            u = entities[-1]
            steps = len(entities) - 1

            if u == target and mask == full_mask:
                if entities in self._emitted:
                    continue
                self._emitted.add(entities)
                step_results = _materialize_steps(graph, entities, converging=converging)
                return RouteResult(
                    entities=entities,
                    key=(steps, unk, m2m, cond),
                    steps=step_results,
                )

            if steps >= max_links:
                continue

            for v in graph.out_neighbors(u):
                is_self = v == u
                if is_self:
                    if not query.self_links or self_used:
                        continue
                    next_mask = mask
                    next_self_used = True
                else:
                    if v in entities:
                        continue
                    if v == target and mask != full_mask:
                        continue
                    bit = via_index.get(v)
                    next_mask = mask | (1 << bit) if bit is not None else mask
                    next_self_used = False

                rem_h = self._heuristic(v, next_mask)
                if rem_h is None:
                    continue
                next_f = steps + 1 + rem_h
                if next_f > max_links:
                    continue

                spec = graph.step(u, v)
                if spec is None:
                    continue

                next_entities = (*entities, v)
                if not converging:
                    d_unk, d_m2m, d_cond = spec.best_cost
                    heapq.heappush(
                        self._heap,
                        (
                            next_f,
                            unk + d_unk,
                            m2m + d_m2m,
                            cond + d_cond,
                            next_entities,
                            0,
                            next_mask,
                            next_self_used,
                        ),
                    )
                else:
                    if phase == 0 and spec.to_one_cond is not None:
                        heapq.heappush(
                            self._heap,
                            (
                                next_f,
                                unk,
                                m2m,
                                cond + spec.to_one_cond,
                                next_entities,
                                0,
                                next_mask,
                                next_self_used,
                            ),
                        )
                    if spec.from_one_cond is not None:
                        heapq.heappush(
                            self._heap,
                            (
                                next_f,
                                unk,
                                m2m,
                                cond + spec.from_one_cond,
                                next_entities,
                                1,
                                next_mask,
                                next_self_used,
                            ),
                        )

        _check_cancelled(self.cancelled)
        self.exhausted = True
        raise StopIteration


def search_paths(
    index: EntityLinkIndex,
    query: PathsQuery,
    cancelled: Cancelled = _never_cancelled,
    *,
    cap: int = SCAN_CAP,
    work_cap: int = WORK_CAP,
) -> PathsSearchOutcome:
    """Best-first A* search returning up to ``cap`` routes in exact ranking order."""
    stream = _PathStream(index, query, cancelled, work_cap=work_cap)
    results: list[RouteResult] = []
    lower_bound = False
    for route in stream:
        results.append(route)
        if len(results) >= cap:
            # Peek if any more routes could exist (conservative: heap non-empty).
            if stream.min_next_steps() is not None:
                lower_bound = True
            break
    _check_cancelled(cancelled)
    if stream.work_exhausted:
        lower_bound = True
    return PathsSearchOutcome(results=results, lower_bound=lower_bound, work_used=stream.pops)


# ---- 2. find_independent_routes ------------------------------------------------------------------


def _pair_score_from_ordinals(
    index: EntityLinkIndex,
    ordinals: frozenset[int],
) -> tuple[int, int, int]:
    """Best-link ``(is_unknown, is_many_to_many, is_conditional)`` across link ordinals on one pair."""
    best_score: tuple[int, int, int] | None = None
    best_flags = (0, 0, 0)
    for ord_ in ordinals:
        record = index.link(ord_)
        mc = multiplicity_class(record.multiplicity)
        hc = 1 if record.condition is not None else 0
        sc = (mc, hc, ord_)
        if best_score is None or sc < best_score:
            best_score = sc
            best_flags = (1 if mc == 2 else 0, 1 if mc == 1 else 0, hc)
    return best_flags


def _evaluate_leg_combo(
    index: EntityLinkIndex,
    participants: tuple[int, ...],
    combo: tuple[RouteResult, ...],
) -> tuple[
    tuple[tuple[tuple[int, int], frozenset[int]], ...],
    tuple[int, int, int, int, int],
    tuple[tuple[int, ...], ...],
    tuple[LegResult, ...],
]:
    pair_links: dict[tuple[int, int], set[int]] = {}
    max_leg_steps = 0
    legs: list[LegResult] = []
    for participant, route in zip(participants, combo):
        max_leg_steps = max(max_leg_steps, len(route.entities) - 1)
        for step in route.steps:
            a, b = step.from_entity_id, step.to_entity_id
            pair = (a, b) if a <= b else (b, a)
            bucket = pair_links.setdefault(pair, set())
            for sl in step.links:
                bucket.add(sl.reading.ordinal)
        legs.append(
            LegResult(
                participant_entity_id=participant,
                entities=route.entities,
                steps=route.steps,
            )
        )

    sig = tuple(sorted((pair, frozenset(ords)) for pair, ords in pair_links.items()))
    unk = 0
    m2m = 0
    cond = 0
    for _, ords in sig:
        u_f, m_f, c_f = _pair_score_from_ordinals(index, ords)
        unk += u_f
        m2m += m_f
        cond += c_f

    key = (len(sig), unk, m2m, cond, max_leg_steps)
    order_key = tuple(route.entities for route in combo)
    return sig, key, order_key, tuple(legs)


def search_independent_routes(
    index: EntityLinkIndex,
    query: IndependentRoutesQuery,
    cancelled: Cancelled = _never_cancelled,
    *,
    cap: int = SCAN_CAP,
    work_cap: int = WORK_CAP,
) -> IndependentRoutesOutcome:
    """Combine best-first per-participant leg streams using the exact exclusive-edge bound."""
    participants = tuple(sorted(query.participants))
    k = len(participants)
    local_budget = _WorkBudget(work_cap)
    streams: list[_PathStream] = []
    for p in participants:
        other_parts = frozenset(q for q in participants if q != p)
        leg_flt = replace(query.flt, avoid=query.flt.avoid | other_parts)
        leg_query = PathsQuery(
            source=query.source,
            target=query.target,
            max_links=query.max_links,
            via=(p,),
            flt=leg_flt,
            self_links=query.self_links,
        )
        streams.append(
            _PathStream(index, leg_query, cancelled, work_cap=work_cap, budget=local_budget)
        )

    legs_per_part: list[list[RouteResult]] = [[] for _ in range(k)]
    # Prime each participant stream with at least 1 leg so we know immediately if any is empty.
    for i, stream in enumerate(streams):
        _check_cancelled(cancelled)
        try:
            legs_per_part[i].append(next(stream))
        except StopIteration:
            pass

    if any(not lst for lst in legs_per_part):
        return IndependentRoutesOutcome(
            results=[],
            lower_bound=any(s.work_exhausted for s in streams),
            work_used=local_budget.used,
        )

    # Merged map: sig -> [key, order_key, legs, alt_count]
    merged: dict[
        tuple[tuple[tuple[int, int], frozenset[int]], ...],
        list[Any],
    ] = {}
    # Max-heap of `-distinct_pairs` of size <= cap for O(1) exact cutoff checks.
    # Because `distinct_pairs == len(sig)` is invariant per signature, updates only occur on new sigs.
    cutoff_heap: list[int] = []
    work_ops = 0
    lower_bound = False

    def record_combo(combo: tuple[RouteResult, ...]) -> None:
        nonlocal work_ops
        work_ops += 1
        local_budget.consume(1)
        sig, key, order_key, legs = _evaluate_leg_combo(index, participants, combo)
        existing = merged.get(sig)
        if existing is None:
            merged[sig] = [key, order_key, legs, 0]
            d_pairs = key[0]
            if len(cutoff_heap) < cap:
                heapq.heappush(cutoff_heap, -d_pairs)
            elif d_pairs < -cutoff_heap[0]:
                heapq.heapreplace(cutoff_heap, -d_pairs)
        else:
            existing[3] += 1
            if (key, order_key) < (existing[0], existing[1]):
                existing[0] = key
                existing[1] = order_key
                existing[2] = legs

    # Seed with the initial (0, 0, ...) combination
    record_combo(tuple(lst[0] for lst in legs_per_part))

    # Expand streams in ascending next-leg step order.
    while True:
        _check_cancelled(cancelled)

        # Pick the non-exhausted stream with the smallest min_next_steps.
        best_i: int | None = None
        best_next_steps: int | None = None
        for i, stream in enumerate(streams):
            if stream.exhausted:
                continue
            ms = stream.min_next_steps()
            if ms is None:
                stream.exhausted = True
                continue
            if best_next_steps is None or ms < best_next_steps:
                best_next_steps = ms
                best_i = i

        if best_i is None:
            break

        # Exact stopping bound when cap is already reached:
        # Every leg of stream `best_i` has >= best_next_steps edges, and the other (k-1)
        # participants each have >= 2 exclusive incident edges -> distinct_pairs >= best_next_steps + 2*(k-1).
        if len(cutoff_heap) >= cap:
            cutoff_distinct = -cutoff_heap[0]
            assert best_next_steps is not None
            if best_next_steps + 2 * (k - 1) > cutoff_distinct:
                lower_bound = True
                break

        if local_budget.remaining <= 0:
            lower_bound = True
            break

        try:
            new_leg = next(streams[best_i])
        except StopIteration:
            continue

        # Combine new_leg with all previously read legs of the other participants.
        other_lists = [
            [new_leg] if idx == best_i else legs_per_part[idx]
            for idx in range(k)
        ]
        legs_per_part[best_i].append(new_leg)

        for combo in itertools.product(*other_lists):
            if (work_ops & 63) == 0:
                _check_cancelled(cancelled)
            if local_budget.remaining <= 0:
                lower_bound = True
                break
            record_combo(combo)

    if any(s.work_exhausted for s in streams):
        lower_bound = True

    all_results = [
        IndependentRouteResult(
            distinct_pair_count=entry[0][0],
            alternative_leg_sets=entry[3],
            key=entry[0],
            order_key=entry[1],
            legs=entry[2],
        )
        for entry in merged.values()
    ]
    all_results.sort(key=lambda r: (r.key, r.order_key))
    if len(all_results) > cap:
        all_results = all_results[:cap]
        lower_bound = True

    return IndependentRoutesOutcome(
        results=all_results,
        lower_bound=lower_bound,
        work_used=local_budget.used,
    )


# ---- 3. find_connecting_subgraphs ----------------------------------------------------------------


def _is_connected_and_valid_unnamed(
    members: tuple[int, ...],
    extra: tuple[int, ...],
    adj: dict[int, set[int]],
) -> bool:
    member_set = set(members)
    for u in extra:
        deg = sum(1 for v in adj.get(u, ()) if v in member_set)
        if deg < 2:
            return False
    start = members[0]
    seen = {start}
    queue: deque[int] = deque([start])
    while queue:
        cur = queue.popleft()
        for nxt in adj.get(cur, ()):
            if nxt in member_set and nxt not in seen:
                seen.add(nxt)
                queue.append(nxt)
    return len(seen) == len(members)


def search_connecting_subgraphs(
    index: EntityLinkIndex,
    query: ConnectingSubgraphsQuery,
    cancelled: Cancelled = _never_cancelled,
    *,
    cap: int = SCAN_CAP,
    work_cap: int = WORK_CAP,
) -> ConnectingSubgraphsOutcome:
    """Find connected induced subgraphs holding source, target, participants, and <= k_unnamed bridges."""
    named = (query.source, query.target, *sorted(query.participants))
    named_set = frozenset(named)
    if named_set & query.avoid:
        return ConnectingSubgraphsOutcome(results=[], lower_bound=False)

    flt = LinkFilter(
        multiplicity=query.multiplicity,
        condition_none=query.condition_none,
        avoid=query.avoid,
    )
    graph = _FilteredGraph(index, flt)

    # Collect undirected usable non-self neighbors for named entities and their 1-hop neighbors.
    adj: dict[int, set[int]] = {}

    def neighbors_of(u: int) -> set[int]:
        hit = adj.get(u)
        if hit is not None:
            return hit
        nbrs = {v for v in graph.out_neighbors(u) if v != u}
        adj[u] = nbrs
        return nbrs

    # Map every non-named neighbor of any named entity to the set of named entities it touches.
    named_touches: dict[int, set[int]] = {}
    for n in named:
        _check_cancelled(cancelled)
        for v in neighbors_of(n):
            if v not in named_set:
                named_touches.setdefault(v, set()).add(n)

    one_bridges = sorted(u for u, touched in named_touches.items() if len(touched) >= 2)
    touching_any = sorted(named_touches)

    # Candidate sets per k
    candidates_by_k: list[list[tuple[int, ...]]] = [[()]]
    if query.k_unnamed >= 1:
        candidates_by_k.append([(u,) for u in one_bridges])
    if query.k_unnamed >= 2:
        pair_set: set[tuple[int, int]] = set()
        # (a) Pairs of 1-entity bridges (even if not directly linked to each other)
        for a, b in itertools.combinations(one_bridges, 2):
            pair_set.add((a, b))
        # (b) Directly linked pairs (u, v) where each touches >= 1 named entity and together >= 2
        touching_set = set(touching_any)
        for u in touching_any:
            _check_cancelled(cancelled)
            for v in neighbors_of(u):
                if v > u and v in touching_set:
                    if len(named_touches[u] | named_touches[v]) >= 2:
                        pair_set.add((u, v))
        candidates_by_k.append(sorted(pair_set))

    results: list[ConnectingSubgraphResult] = []
    work_ops = 0
    lower_bound = False

    for k_idx, candidates in enumerate(candidates_by_k):
        if lower_bound:
            break
        k_results: list[ConnectingSubgraphResult] = []
        for extra in candidates:
            if (work_ops & 63) == 0:
                _check_cancelled(cancelled)
            if work_ops >= work_cap:
                lower_bound = True
                break
            work_ops += 1

            members = tuple(sorted(named_set | set(extra)))
            for m in members:
                neighbors_of(m)
            if not _is_connected_and_valid_unnamed(members, extra, adj):
                continue

            # Induced pairs (a < b) in ascending forward reading
            member_set = set(members)
            pairs_list: list[SubgraphPairResult] = []
            unk = 0
            m2m = 0
            cond = 0
            for a in members:
                for b in sorted(v for v in adj[a] if v > a and v in member_set):
                    spec = graph.step(a, b)
                    if spec is None:
                        continue
                    best_r = min(spec.readings, key=reading_score)
                    mc = multiplicity_class(best_r.multiplicity)
                    if mc == 2:
                        unk += 1
                    elif mc == 1:
                        m2m += 1
                    if best_r.condition is not None:
                        cond += 1
                    distinct_ords = {r.ordinal for r in spec.readings}
                    step_links = tuple(
                        StepLinkResult(reading=r, is_best=(r == best_r), phase=None)
                        for r in spec.readings
                    )
                    pairs_list.append(
                        SubgraphPairResult(
                            endpoint_a=a,
                            endpoint_b=b,
                            link_count=len(distinct_ords),
                            excluded_link_count=spec.total_links - len(distinct_ords),
                            links=step_links,
                        )
                    )
            key = (k_idx, len(pairs_list), unk, m2m, cond)
            if len(results) >= cap:
                lower_bound = True
                break
            k_results.append(
                ConnectingSubgraphResult(
                    entities=members,
                    unnamed=extra,
                    key=key,
                    pairs=tuple(pairs_list),
                )
            )

        k_results.sort(key=lambda r: (r.key, r.entities))
        remaining_slots = cap - len(results)
        if len(k_results) > remaining_slots:
            results.extend(k_results[:remaining_slots])
            lower_bound = True
            break
        results.extend(k_results)

    _check_cancelled(cancelled)
    results.sort(key=lambda r: (r.key, r.entities))
    return ConnectingSubgraphsOutcome(
        results=results, lower_bound=lower_bound, work_used=work_ops
    )


# ---- Tie grouping helper -------------------------------------------------------------------------


def assign_tie_groups(
    items: list[Any],
) -> tuple[list[tuple[int, Any]], int]:
    """Assign 0-based tie groups by ``item.key`` and return ``(grouped_items, tie_group_count)``."""
    out: list[tuple[int, Any]] = []
    group = -1
    last_key: Any = None
    for item in items:
        if item.key != last_key:
            group += 1
            last_key = item.key
        out.append((group, item))
    return out, group + 1 if out else 0


# ---- Single-pass filter_report helpers -----------------------------------------------------------


def _route_tags(steps: tuple[StepResult, ...]) -> tuple[bool, bool, bool, bool, bool]:
    """Tag one unfiltered route for ``(to_one, from_one, converging, always_match, unconditional)``."""
    to_one = True
    from_one = True
    always_match = True
    unconditional = True
    can_0 = True
    can_1 = False
    for step in steps:
        readings = [sl.reading for sl in step.links]
        has_to_one = any(r.multiplicity in TO_ONE for r in readings)
        has_from_one = any(r.multiplicity in FROM_ONE for r in readings)
        if not has_to_one:
            to_one = False
        if not has_from_one:
            from_one = False
        if not any(r.match_existence is MatchExistence.ALWAYS for r in readings):
            always_match = False
        if not any(r.condition is None for r in readings):
            unconditional = False
        next_0 = can_0 and has_to_one
        next_1 = (can_0 or can_1) and has_from_one
        can_0, can_1 = next_0, next_1
    converging = can_0 or can_1
    return to_one, from_one, converging, always_match, unconditional


def paths_filter_report(
    index: EntityLinkIndex,
    query: PathsQuery,
    cancelled: Cancelled = _never_cancelled,
) -> PathsFilterReportData:
    unfiltered_query = replace(
        query,
        flt=LinkFilter(avoid=query.flt.avoid),
    )
    outcome = search_paths(index, unfiltered_query, cancelled)
    lb = outcome.lower_bound
    by_links: Counter[int] = Counter()
    fewer = 0
    to_one_n = 0
    from_one_n = 0
    conv_n = 0
    always_n = 0
    uncond_n = 0
    through: Counter[int] = Counter()

    for route in outcome.results:
        n_steps = len(route.steps)
        by_links[n_steps] += 1
        if n_steps < query.max_links:
            fewer += 1
        ends = {route.entities[0], route.entities[-1]}
        for mid in set(route.entities[1:-1]) - ends:
            through[mid] += 1
        t1, f1, cv, am, uc = _route_tags(route.steps)
        to_one_n += int(t1)
        from_one_n += int(f1)
        conv_n += int(cv)
        always_n += int(am)
        uncond_n += int(uc)

    top_through = sorted(through.items(), key=lambda item: (-item[1], item[0]))[:THROUGH_LIMIT]
    return PathsFilterReportData(
        unfiltered=Count(len(outcome.results), lb),
        by_links=dict(sorted(by_links.items())),
        fewer_links_total=fewer,
        to_one=Count(to_one_n, lb),
        from_one=Count(from_one_n, lb),
        converging=Count(conv_n, lb),
        always_match=Count(always_n, lb),
        unconditional=Count(uncond_n, lb),
        through=top_through,
    )


def independent_routes_filter_report(
    index: EntityLinkIndex,
    query: IndependentRoutesQuery,
    cancelled: Cancelled = _never_cancelled,
    *,
    cap: int = SCAN_CAP,
    work_cap: int = WORK_CAP,
) -> IndependentRoutesFilterReportData:
    participants = tuple(sorted(query.participants))
    k = len(participants)
    # Enumerate each participant's unfiltered legs directly so `leg_counts` reflects the true
    # unfiltered enumeration count even when another participant has zero legs.
    leg_lists: list[list[RouteResult]] = []
    leg_counts: dict[int, int] = {}
    legs_lb = False
    for p in participants:
        other_parts = frozenset(q for q in participants if q != p)
        leg_query = PathsQuery(
            source=query.source,
            target=query.target,
            max_links=query.max_links,
            via=(p,),
            flt=LinkFilter(avoid=query.flt.avoid | other_parts),
            self_links=query.self_links,
        )
        leg_out = search_paths(index, leg_query, cancelled, cap=cap, work_cap=work_cap)
        leg_lists.append(leg_out.results)
        leg_counts[p] = len(leg_out.results)
        legs_lb = legs_lb or leg_out.lower_bound

    if any(not lst for lst in leg_lists):
        zero = Count(0, legs_lb)
        return IndependentRoutesFilterReportData(
            unfiltered=zero,
            to_one=zero,
            from_one=zero,
            converging=zero,
            always_match=zero,
            unconditional=zero,
            leg_counts=leg_counts,
        )

    # Merge combinations from the precomputed best-first leg lists with exact cutoff & work cap.
    merged: dict[tuple[tuple[tuple[int, int], frozenset[int]], ...], list[Any]] = {}
    cutoff_heap: list[int] = []
    cursors = [1] * k
    work_ops = 0
    merge_lb = False

    def record_combo(combo: tuple[RouteResult, ...]) -> None:
        nonlocal work_ops
        work_ops += 1
        sig, key, order_key, legs = _evaluate_leg_combo(index, participants, combo)
        existing = merged.get(sig)
        if existing is None:
            merged[sig] = [key, order_key, legs]
            d_pairs = key[0]
            if len(cutoff_heap) < cap:
                heapq.heappush(cutoff_heap, -d_pairs)
            elif d_pairs < -cutoff_heap[0]:
                heapq.heapreplace(cutoff_heap, -d_pairs)
        elif (key, order_key) < (existing[0], existing[1]):
            existing[0] = key
            existing[1] = order_key
            existing[2] = legs

    record_combo(tuple(lst[0] for lst in leg_lists))
    while True:
        _check_cancelled(cancelled)
        if work_ops >= work_cap:
            merge_lb = True
            break
        best_i: int | None = None
        best_next_steps: int | None = None
        for i in range(k):
            if cursors[i] >= len(leg_lists[i]):
                continue
            steps = leg_lists[i][cursors[i]].key[0]
            if best_next_steps is None or steps < best_next_steps:
                best_next_steps = steps
                best_i = i
        if best_i is None:
            break
        if len(cutoff_heap) >= cap:
            assert best_next_steps is not None
            if best_next_steps + 2 * (k - 1) > -cutoff_heap[0]:
                merge_lb = True
                break
        new_leg = leg_lists[best_i][cursors[best_i]]
        other_lists = [
            [new_leg] if idx == best_i else leg_lists[idx][: cursors[idx]]
            for idx in range(k)
        ]
        cursors[best_i] += 1
        for combo in itertools.product(*other_lists):
            if (work_ops & 63) == 0:
                _check_cancelled(cancelled)
            record_combo(combo)
            if work_ops >= work_cap:
                merge_lb = True
                break

    all_entries = sorted(merged.values(), key=lambda e: (e[0], e[1]))
    if len(all_entries) > cap:
        all_entries = all_entries[:cap]
        merge_lb = True

    lb = legs_lb or merge_lb
    to_one_n = 0
    from_one_n = 0
    conv_n = 0
    always_n = 0
    uncond_n = 0

    for entry in all_entries:
        all_t1 = True
        all_f1 = True
        all_cv = True
        all_am = True
        all_uc = True
        for leg in entry[2]:
            t1, f1, cv, am, uc = _route_tags(leg.steps)
            all_t1 = all_t1 and t1
            all_f1 = all_f1 and f1
            all_cv = all_cv and cv
            all_am = all_am and am
            all_uc = all_uc and uc
        to_one_n += int(all_t1)
        from_one_n += int(all_f1)
        conv_n += int(all_cv)
        always_n += int(all_am)
        uncond_n += int(all_uc)

    return IndependentRoutesFilterReportData(
        unfiltered=Count(len(all_entries), lb),
        to_one=Count(to_one_n, lb),
        from_one=Count(from_one_n, lb),
        converging=Count(conv_n, lb),
        always_match=Count(always_n, lb),
        unconditional=Count(uncond_n, lb),
        leg_counts=leg_counts,
    )


def connecting_subgraphs_filter_report(
    index: EntityLinkIndex,
    query: ConnectingSubgraphsQuery,
    cancelled: Cancelled = _never_cancelled,
) -> ConnectingSubgraphsFilterReportData:
    unfiltered_query = replace(query, multiplicity=None, condition_none=False)
    outcome = search_connecting_subgraphs(index, unfiltered_query, cancelled)
    lb = outcome.lower_bound
    uncond_n = 0
    for item in outcome.results:
        if all(any(sl.reading.condition is None for sl in pair.links) for pair in item.pairs):
            uncond_n += 1
    return ConnectingSubgraphsFilterReportData(
        unfiltered=Count(len(outcome.results), lb),
        unconditional=Count(uncond_n, lb),
    )


# ---- Relaxations (within-method and cross-method, §5.3.4) ----------------------------------------


def _should_keep_within(rel_total: int, main_total: int) -> bool:
    return rel_total > main_total


def _within_cap(main_total: int) -> int:
    if main_total >= SCAN_CAP:
        return 0
    return min(SCAN_CAP, max(RELAXATION_CAP, main_total + 1))


def _id_of(index: EntityLinkIndex, entity_id: int) -> str:
    return index.identity_of(entity_id).identity_id


def paths_relaxations(
    index: EntityLinkIndex,
    query: PathsQuery,
    main_total: int,
    cancelled: Cancelled = _never_cancelled,
    *,
    sweep_work_cap: int = RELAXATION_SWEEP_WORK_CAP,
) -> list[RelaxationOutcome]:
    cap = _within_cap(main_total)
    budget = _WorkBudget(sweep_work_cap)
    flt = query.flt
    out: list[RelaxationOutcome] = []

    def try_within(change: dict[str, Any], relaxed: PathsQuery) -> None:
        if cap <= 0:
            return
        sub_cap = budget.sub_cap()
        if sub_cap <= 0:
            return
        res = search_paths(index, relaxed, cancelled, cap=cap, work_cap=sub_cap)
        budget.consume(res.work_used)
        if _should_keep_within(len(res.results), main_total):
            out.append(RelaxationOutcome(None, change, len(res.results), res.lower_bound))

    if flt.multiplicity is not None:
        if not flt.converging and flt.multiplicity <= TO_ONE:
            widened = flt.multiplicity | {Multiplicity.ONE_TO_MANY}
            try_within(
                {"multiplicity": sorted(m.value for m in widened), "order": "converging"},
                replace(query, flt=replace(flt, multiplicity=widened, converging=True)),
            )
        try_within(
            {"multiplicity": None, "order": "any"} if flt.converging else {"multiplicity": None},
            replace(query, flt=replace(flt, multiplicity=None, converging=False)),
        )
    elif flt.converging:
        try_within(
            {"order": "any"},
            replace(query, flt=replace(flt, converging=False)),
        )

    if flt.match_existence is not None:
        try_within(
            {"match_existence": None},
            replace(query, flt=replace(flt, match_existence=None)),
        )
    if flt.condition_none:
        try_within(
            {"condition": "any"},
            replace(query, flt=replace(flt, condition_none=False)),
        )
    for avoided in sorted(flt.avoid):
        rest = flt.avoid - {avoided}
        try_within(
            {"avoid_identity_ids": [_id_of(index, e) for e in sorted(rest)]},
            replace(query, flt=replace(flt, avoid=rest)),
        )
    if query.via:
        for dropped in query.via:
            rest_via = tuple(v for v in query.via if v != dropped)
            try_within(
                {"via_identity_ids": [_id_of(index, e) for e in rest_via]},
                replace(query, via=rest_via),
            )
    if not query.self_links:
        try_within(
            {"self_links": True},
            replace(query, self_links=True),
        )
    if query.max_links < MAX_PATH_LINKS:
        try_within(
            {"max_links": query.max_links + 1},
            replace(query, max_links=query.max_links + 1),
        )

    # Cross-method relaxations when 2–3 via entities are present
    if 2 <= len(query.via) <= 3:
        parts = tuple(sorted(query.via))
        part_ids = [_id_of(index, e) for e in parts]

        sub_cap = budget.sub_cap()
        if sub_cap > 0:
            ir_query = IndependentRoutesQuery(
                source=query.source,
                target=query.target,
                participants=parts,
                max_links=max(2, query.max_links),
                flt=flt,
                self_links=query.self_links,
            )
            ir_res = search_independent_routes(
                index, ir_query, cancelled, cap=RELAXATION_CAP, work_cap=sub_cap
            )
            budget.consume(ir_res.work_used)
            if ir_res.results:
                out.append(
                    RelaxationOutcome(
                        "graph.find_independent_routes",
                        {"participant_identity_ids": part_ids},
                        len(ir_res.results),
                        ir_res.lower_bound,
                    )
                )

        sub_cap = budget.sub_cap()
        if sub_cap > 0:
            sg_mult = flt.multiplicity if is_symmetric_multiplicities(flt.multiplicity) else None
            sg_query = ConnectingSubgraphsQuery(
                source=query.source,
                target=query.target,
                participants=parts,
                k_unnamed=0,
                multiplicity=sg_mult,
                condition_none=flt.condition_none,
                avoid=flt.avoid,
            )
            sg_res = search_connecting_subgraphs(
                index, sg_query, cancelled, cap=RELAXATION_CAP, work_cap=sub_cap
            )
            budget.consume(sg_res.work_used)
            if sg_res.results:
                sg_change: dict[str, Any] = {"participant_identity_ids": part_ids, "k_unnamed": 0}
                if flt.multiplicity is not None and sg_mult is None:
                    sg_change["multiplicity"] = None
                if flt.match_existence is not None:
                    sg_change["match_existence"] = None
                if flt.converging:
                    sg_change["order"] = "any"
                out.append(
                    RelaxationOutcome(
                        "graph.find_connecting_subgraphs",
                        sg_change,
                        len(sg_res.results),
                        sg_res.lower_bound,
                    )
                )

    return out


def independent_routes_relaxations(
    index: EntityLinkIndex,
    query: IndependentRoutesQuery,
    main_total: int,
    cancelled: Cancelled = _never_cancelled,
    *,
    sweep_work_cap: int = RELAXATION_SWEEP_WORK_CAP,
) -> list[RelaxationOutcome]:
    cap = _within_cap(main_total)
    budget = _WorkBudget(sweep_work_cap)
    flt = query.flt
    parts = tuple(sorted(query.participants))
    out: list[RelaxationOutcome] = []

    def try_within(change: dict[str, Any], relaxed: IndependentRoutesQuery) -> None:
        if cap <= 0:
            return
        sub_cap = budget.sub_cap()
        if sub_cap <= 0:
            return
        res = search_independent_routes(index, relaxed, cancelled, cap=cap, work_cap=sub_cap)
        budget.consume(res.work_used)
        if _should_keep_within(len(res.results), main_total):
            out.append(RelaxationOutcome(None, change, len(res.results), res.lower_bound))

    if flt.multiplicity is not None:
        if not flt.converging and flt.multiplicity <= TO_ONE:
            widened = flt.multiplicity | {Multiplicity.ONE_TO_MANY}
            try_within(
                {"multiplicity": sorted(m.value for m in widened), "order": "converging"},
                replace(query, flt=replace(flt, multiplicity=widened, converging=True)),
            )
        try_within(
            {"multiplicity": None, "order": "any"} if flt.converging else {"multiplicity": None},
            replace(query, flt=replace(flt, multiplicity=None, converging=False)),
        )
    elif flt.converging:
        try_within(
            {"order": "any"},
            replace(query, flt=replace(flt, converging=False)),
        )

    if flt.match_existence is not None:
        try_within(
            {"match_existence": None},
            replace(query, flt=replace(flt, match_existence=None)),
        )
    if flt.condition_none:
        try_within(
            {"condition": "any"},
            replace(query, flt=replace(flt, condition_none=False)),
        )
    for avoided in sorted(flt.avoid):
        rest = flt.avoid - {avoided}
        try_within(
            {"avoid_identity_ids": [_id_of(index, e) for e in sorted(rest)]},
            replace(query, flt=replace(flt, avoid=rest)),
        )
    if len(parts) == 3:
        for dropped in parts:
            rest_parts = tuple(p for p in parts if p != dropped)
            try_within(
                {"participant_identity_ids": [_id_of(index, e) for e in rest_parts]},
                replace(query, participants=rest_parts),
            )
    if not query.self_links:
        try_within(
            {"self_links": True},
            replace(query, self_links=True),
        )
    if query.max_links < MAX_PATH_LINKS:
        try_within(
            {"max_links": query.max_links + 1},
            replace(query, max_links=query.max_links + 1),
        )

    # Cross-method relaxations
    if len(parts) == 2:
        for kept in parts:
            sub_cap = budget.sub_cap()
            if sub_cap <= 0:
                break
            fp_query = PathsQuery(
                source=query.source,
                target=query.target,
                max_links=query.max_links,
                via=(kept,),
                flt=flt,
                self_links=query.self_links,
            )
            fp_res = search_paths(index, fp_query, cancelled, cap=RELAXATION_CAP, work_cap=sub_cap)
            budget.consume(fp_res.work_used)
            if fp_res.results:
                out.append(
                    RelaxationOutcome(
                        "graph.find_paths",
                        {"via_identity_ids": [_id_of(index, kept)]},
                        len(fp_res.results),
                        fp_res.lower_bound,
                    )
                )

    sub_cap = budget.sub_cap()
    if sub_cap > 0:
        sg_mult = flt.multiplicity if is_symmetric_multiplicities(flt.multiplicity) else None
        sg_query = ConnectingSubgraphsQuery(
            source=query.source,
            target=query.target,
            participants=parts,
            k_unnamed=0,
            multiplicity=sg_mult,
            condition_none=flt.condition_none,
            avoid=flt.avoid,
        )
        sg_res = search_connecting_subgraphs(
            index, sg_query, cancelled, cap=RELAXATION_CAP, work_cap=sub_cap
        )
        budget.consume(sg_res.work_used)
        if sg_res.results:
            sg_change: dict[str, Any] = {
                "participant_identity_ids": [_id_of(index, e) for e in parts],
                "k_unnamed": 0,
            }
            if flt.multiplicity is not None and sg_mult is None:
                sg_change["multiplicity"] = None
            if flt.match_existence is not None:
                sg_change["match_existence"] = None
            if flt.converging:
                sg_change["order"] = "any"
            out.append(
                RelaxationOutcome(
                    "graph.find_connecting_subgraphs",
                    sg_change,
                    len(sg_res.results),
                    sg_res.lower_bound,
                )
            )

    return out


def connecting_subgraphs_relaxations(
    index: EntityLinkIndex,
    query: ConnectingSubgraphsQuery,
    main_total: int,
    cancelled: Cancelled = _never_cancelled,
    *,
    sweep_work_cap: int = RELAXATION_SWEEP_WORK_CAP,
) -> list[RelaxationOutcome]:
    cap = _within_cap(main_total)
    budget = _WorkBudget(sweep_work_cap)
    parts = tuple(sorted(query.participants))
    out: list[RelaxationOutcome] = []

    def try_within(change: dict[str, Any], relaxed: ConnectingSubgraphsQuery) -> None:
        if cap <= 0:
            return
        sub_cap = budget.sub_cap()
        if sub_cap <= 0:
            return
        res = search_connecting_subgraphs(index, relaxed, cancelled, cap=cap, work_cap=sub_cap)
        budget.consume(res.work_used)
        if _should_keep_within(len(res.results), main_total):
            out.append(RelaxationOutcome(None, change, len(res.results), res.lower_bound))

    if query.multiplicity is not None:
        try_within({"multiplicity": None}, replace(query, multiplicity=None))
    if query.condition_none:
        try_within({"condition": "any"}, replace(query, condition_none=False))
    for avoided in sorted(query.avoid):
        rest = query.avoid - {avoided}
        try_within(
            {"avoid_identity_ids": [_id_of(index, e) for e in sorted(rest)]},
            replace(query, avoid=rest),
        )
    if query.k_unnamed < 2:
        try_within(
            {"k_unnamed": query.k_unnamed + 1},
            replace(query, k_unnamed=query.k_unnamed + 1),
        )

    # Cross-method relaxations
    base_flt = LinkFilter(
        multiplicity=query.multiplicity,
        condition_none=query.condition_none,
        avoid=query.avoid,
    )
    part_ids = [_id_of(index, e) for e in parts]

    if 2 <= len(parts) <= 3:
        sub_cap = budget.sub_cap()
        if sub_cap > 0:
            ir_query = IndependentRoutesQuery(
                source=query.source,
                target=query.target,
                participants=parts,
                max_links=2,
                flt=base_flt,
                self_links=False,
            )
            ir_res = search_independent_routes(
                index, ir_query, cancelled, cap=RELAXATION_CAP, work_cap=sub_cap
            )
            budget.consume(ir_res.work_used)
            if ir_res.results:
                out.append(
                    RelaxationOutcome(
                        "graph.find_independent_routes",
                        {"participant_identity_ids": part_ids},
                        len(ir_res.results),
                        ir_res.lower_bound,
                    )
                )

    sub_cap = budget.sub_cap()
    if sub_cap > 0:
        fp_max_links = max(2, len(parts) + 1)
        fp_query = PathsQuery(
            source=query.source,
            target=query.target,
            max_links=fp_max_links,
            via=parts,
            flt=base_flt,
            self_links=False,
        )
        fp_res = search_paths(index, fp_query, cancelled, cap=RELAXATION_CAP, work_cap=sub_cap)
        budget.consume(fp_res.work_used)
        if fp_res.results:
            fp_change: dict[str, Any] = {"via_identity_ids": part_ids}
            if fp_max_links > 2:
                fp_change["max_links"] = fp_max_links
            out.append(
                RelaxationOutcome(
                    "graph.find_paths",
                    fp_change,
                    len(fp_res.results),
                    fp_res.lower_bound,
                )
            )

    return out
