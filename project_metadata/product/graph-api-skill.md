# Product requirements: graph API skill

In the skill context, an abstract knowledge graph (AKG) is a two-layer cut of the data knowledge graph—linking business-term logical entities and entity links to their realizing datasets and concrete directed edges provided by the local service.

## Purpose

- **Tool discovery:** Document the graph service API and how to invoke it through the installed local CLI client.
- **Analytical workflow:** Guide agents through two-layer discovery (logical layer to dataset layer), large-response context discipline, and two-layer AKG authoring.

## Non-goals

The skill does not generate queries or translate an AKG into a query language.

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
| 3.1 | Follow a two-layer workflow: discover business entities and logical connectivity first (`search`, `get_entity_links`, `find_paths`), then resolve selected logical links to realizing datasets and concrete directed edges (`get_entity_definitions`, `get_dataset`, `get_dataset_edges`, `get_relationship`). |
| 3.2 | Keep working context compact on large catalogs by preferring aggregated or essential views, using direct `get_relationship` lookups once endpoint definition IDs are known on high-fan-out datasets, and programmatically slicing stashed large responses from the CLI's summary pointer. |

Note: the graph model has no statistics fields. The metadata category is covered in future product roadmap.
