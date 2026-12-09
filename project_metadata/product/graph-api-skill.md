# Product requirements: graph API skill

In the skill context, an abstract knowledge graph (AKG) is a three-layer evidence and transformation blueprint—linking business-term logical entities and entity links (`logical`) to catalog-grounded datasets with mandatory grain and concrete directed edges (`physical`), and closing over them with proof-tagged dialect-neutral ANSI SQL CTEs (`transformation`) or an evidence-backed `unresolved` outcome.

## Purpose

- **Tool discovery:** Document the graph service API and how to invoke it through the installed local CLI client.
- **Analytical workflow:** Guide agents through a bounded two-phase iterative spiral workflow (`logical` and `physical` discovery in Pass 1 with short-circuit to `unresolved` on confirmed blockers; closed Layer-3 transformation synthesis in Pass 2 with bounded spiral refinement), large-response context discipline, and three-layer AKG authoring and validation.

## Non-goals

The skill does not execute SQL against source databases, read row-level source data, or supply data statistics.

## Tool and API access

| ID | Clause |
| --- | --- |
| 1.1 | Provide complete, up-to-date graph service API documentation covering all served methods, parameters, bounds, and response schemas. |
| 1.2 | The skill contains no references to project source code. Required public contracts, including the AKG JSON Schema and format guide, live inside the skill directory. |
| 1.3 | The skill imposes no rules restricting resource usage such as API call counts. |

## Distribution and Setup

| ID | Clause |
| --- | --- |
| 2.1 | The skill follows the Agent Skills open standard as a declarative, script-free user-scoped skill (`~/.agents/skills/query-graph-api`). Its setup section names the installed local CLI prerequisite (`data-ontology-graph-client` on `PATH`). |
| 2.2 | The installed CLI locates the local graph service via the shared per-user service home without requiring user configuration and starts the on-demand daemon automatically when needed. |
| 2.3 | A future release will target a Model Context Protocol (MCP) server. |

## Best Practices for AI Agents

| ID | Clause |
| --- | --- |
| 3.1 | Follow a bounded two-phase spiral workflow (`max_iterations = 2` default): in Pass 1, discover business entities and logical connectivity (`search`, `get_entity_links`, `find_paths` with ubiquitous-hub avoidance), then resolve realizing datasets with mandatory `grain` and concrete directed edges (`get_entity_definitions`, `get_dataset`, `get_dataset_edges`, `get_relationship`), short-circuiting directly to `resolution: "unresolved"` with `unresolved_reasons` and `gaps` if a blocking catalog absence or blocking `unknown` is confirmed; in Pass 2, synthesize the Layer-3 proof-tagged ANSI SQL CTEs strictly over Layers 1 and 2, backtracking once to Pass 1 if a missing catalog dependency is uncovered, and pruning unused Layer-2 columns on `resolved` AKGs. |
| 3.2 | Keep working context compact on large catalogs by batching independent lookups via large heterogeneous ordered batch RPCs, tightening server-side filters on calls likely to return bloated payloads (narrow `kind` and bounded `limit` on `search`; `get_dataset` projection and filtering via `detail`, `column_names`, `column_query`, and `identity_ids`; `get_entity_links` target filtering via `target_identity_ids`), preferring aggregated or essential views during discovery, using direct `get_relationship` lookups once endpoint definition IDs are known on high-fan-out datasets, programmatically slicing stashed large responses from the CLI's summary pointer, and omitting optional descriptive metadata (`descriptor.synonyms`, `descriptor.tags`, `columns[].synonyms`) from AKGs when not needed for disambiguation. |

Note: the graph model has no statistics fields. The metadata category is covered in future product roadmap.
