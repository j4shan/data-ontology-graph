# Product functional requirements

## Actors

| ID | Clause |
| --- | --- |
| 1.1 | The primary user is an AI reasoning agent on the local machine working on a SQL query task in a hybrid data system with both OLTP and OLAP queries. It reads published knowledge through the local tool interface and cannot change that knowledge. |
| 1.3 | A knowledge maintainer, human or external agent, authors and iteratively refines the YAML source of truth, then requests validation, rebuild, and publication in batches. |

## Capabilities

### Knowledge access

| ID | Clause |
| --- | --- |
| 2.1.1 | An agent can discover graph objects and relationships relevant to a query task and assemble a task-specific AKG from coordinated responses. Candidate selection, semantic relevance, path selection, and AKG content remain the agent's responsibility. Object discovery and lookup are specified in product/object-search.md §1, Object discovery and lookup; navigation is specified in product/graph-navigation.md §1, Graph navigation. |
| 2.1.14 | Graph references supplied by an agent, including references obtained from external tools, must resolve in the served snapshot. |

### Knowledge maintenance

| ID | Clause |
| --- | --- |
| 2.2.1 | A maintainer can submit batch changes to the YAML source files, including logical entities, cross-entity relationships, datasets and their entity definitions, the YAML schema, and annotations, then request validation, rebuild, and publication. The builder validates stated cross-entity relationships and tracks where logical entities have entity definitions on datasets. Relationships between entity definitions are derived from their memberships. |
| 2.2.2 | Every build consumes one complete YAML intermediary from a configurable operating-system path: either one assembled file or one finalized directory whose sibling manifest inventories its collection files. |
| 2.2.3 | Schema and contract validation gates ingestion. A manifest, collection file, or assembled intermediary that violates its source-controlled contract is rejected with findings that name the invalid location and rule, before graph construction begins. |
| 2.2.5 | Deterministic rule violations, including incompatible references and duplicate definitions, are reported and never auto-resolved. |
| 2.2.6 | Each rebuild produces a complete snapshot candidate and a build report. The report lists definition validation failures, unresolved references to datasets or logical entities, and incompatible entity definitions. It gives counts of entity definitions, cross-entity relationships, and entity links. It lists every unknown claim on a dataset, entity definition, or entity link. Findings for datasets and entity definitions identify the affected objects by stable IDs. Each finding for an entity link identifies the endpoint pair and the specific entity link within that pair. The build report omits implicit pairs of entity definitions. When a relationship between entity definitions is requested, the graph reports any unknown derived claims on that relationship. |
| 2.2.7 | Publication accepts only a candidate that passes rule-based validation and replaces the one current graph artifact as a complete unit. |
| 2.2.8 | Membership-derived endpoint pairing for a relationship between entity definitions changes only after a referenced entity definition changes and the graph is rebuilt; sparse relationship annotations and independently authored cross-entity links can change on rebuild without definition changes. |
| 2.2.9 | A maintainer can install, start, reload, check the status of, and uninstall the local graph service against the current artifact's stable path. |

### AKG resolution

| ID | Clause |
| --- | --- |
| 2.4.1 | An agent can follow the `query-graph-api` skill bundled with this project to build a three-layer AKG for one objective in a local file—grounding business entities, certified entity links (with their readings, conditions, and authoritative claims), datasets, mandatory row-key dataset grains, stated pivot realizations when cited, and verified edges from graph responses, expressing an abstract SQL transformation closed over that evidence (or declaring an evidence-backed `unresolved` outcome when blocked)—and can finalize it after validating schema, transformation closure, documented condition handling for every cited conditional entity link on `resolved` AKGs, grain/multiplicity safety, and catalog facts against the graph service or YAML intermediary. |

## Concepts

The graph model (business and logical entities, datasets, relationships, and typed claims) is specified in
[graph-model.md](graph-model.md); clauses 3.1.x–3.3.x and 3.4.1 moved there.

### Knowledge lifecycle

| ID | Clause |
| --- | --- |
| 3.4.2 | The YAML intermediary is the source-independent knowledge source of truth: complete dataset and logical-entity definitions, not patches over another catalog. |
| 3.4.3 | The intermediary may come from original DDL, from DDL plus human or agent feedback, or from direct human or agent authoring. Every mode produces one complete intermediary. |
| 3.4.4 | The current graph artifact is the one published offline copy agents read. Changes reach it only through a validated batch rebuild and whole-artifact publication, never by mutation in place. |

### Abstract knowledge graph

| ID | Clause |
| --- | --- |
| 3.5.1 | An abstract knowledge graph (AKG) is the three-layer intermediate knowledge representation an answering agent builds for one analytical objective between catalog graph metadata and downstream SQL; no single tool response is itself an AKG. Its `logical` layer captures selected business-term logical entities and cited, certified entity links (`entity_link_id`, `reading`, `relation`, optional `condition`, role labels, and authoritative claims—never dataset-derived claims) together with their realizing dataset IDs; joining two entities with no certified entity link is recorded as a `missing_link` gap rather than as a logical link. Its `physical` layer captures pure catalog-grounded realizing datasets—each with mandatory row-key `grain` (required `columns` plus optional/possibly-empty `description`, or explicit `unknown`)—optional stated pivot definition citations (`from_definition` and `to_definition`), and concrete directed edges between entity definitions, preserving claims and explicit unknowns unchanged with statistics reserved for a future release. Its `transformation` layer expresses general connectivity (multi-column, conformed-dimension, polymorphic-guarded, and temporal/range joins), link-condition filtering, and analytical computation as proof-tagged, dialect-neutral ANSI SQL CTEs strictly closed over the `logical` and `physical` layers. |
| 3.5.3 | One AKG holds everything that serves one objective, with connected components derived independently on the `logical` and `physical` layers and an explicit top-level `resolution` (`resolved` or `unresolved`). Disconnected components are valid on Layers 1 and 2 when the objective aligns independent facts via Layer 3 or when catalog knowledge lacks a valid business path. When catalog evidence cannot support a valid transformation—due to a missing link, absent business concept, unguarded polymorphic link, unsatisfiable link condition, or blocking `unknown` dataset grain or join multiplicity ahead of additive aggregation—the AKG declares `resolution: "unresolved"`, omits the `transformation` layer, preserves verified partial evidence on Layers 1 and 2, records typed `gaps`, and supplies one or more natural-language justification statements (`unresolved_reasons`). The agent never invents an unbacked connection or sums across unverified multiplicity or grain. A question with materially different readings has one objective, and one AKG, per reading. |
| 3.5.5 | Layer 2 (`physical`) holds catalog-verifiable evidence, stated pivot definition citations (with optional condition-handling notes), and role disambiguation only; SQL join types, executable link-condition predicates, filters, flags, aggregations, and multi-fact alignments live exclusively in Layer 3 (`transformation`). Every Layer-3 SQL join (except a `CROSS JOIN` against a verified 1-row scalar total) carries a closed catalog-proof tag (`direct_edge`, `conformed_identity`, `polymorphic_guard`, or `domain_range`), every unbound domain literal (when column `description` lacks exact codes) uses a declared parameter binding linked to a `domain_unknown` gap, grain-changing CTEs declare explicit row grain, and multi-grain objectives expose named `outputs`. Typed `gaps` (`missing_link`, `missing_concept`, `polymorphic_link`, `metadata_unknown`, `domain_unknown`, `ambiguous_requirement`) remain distinct from catalog facts and never alter a graph claim or introduce unverified datasets or relationships. |

## Exclusions

### Scope

| ID | Clause |
| --- | --- |
| 4.1.1 | The graph service does not generate or execute queries, read source data, perform SQL dialect translation, or choose a single execution path or physical replica. AKG validation checks schema conformance, catalog-fact fidelity, abstract SQL table/column closure, join-proof grounding, parameter bindings, and grain/multiplicity safety without executing SQL or consulting row-level statistics. |
| 4.1.3 | The graph service reads no source data. |
| 4.1.5 | The local service is read-only and sessionless: it accepts no knowledge changes, validation, rebuild, or publication requests, retains no client state, and takes no caller-held intermediate results as input. |
| 4.1.7 | The builder accepts only complete project-schema YAML. It reads no external definition formats, applies no overlays or override precedence, infers no relationships from database keys, and does not assess or repair the business meaning of schema-valid knowledge. |
| 4.1.12 | The product does not score agent-assembled AKGs or measure the tools' effect on downstream GenAI or SQL-query accuracy. |

### Reserved for a future release

| ID | Clause |
| --- | --- |
| 4.2.1 | Reserved for a later release: source change subscription that queues batch refreshes, usage statistics, human approval of collected knowledge, serving data statistics, an online knowledge store, retrieval instrumentation that never alters response semantics, and caller-supplied intermediate results pinned to a snapshot. |
