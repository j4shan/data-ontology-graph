# Figure Prompt: AI-Agent Native Graph Navigation API & Local Shared Daemon

Target image: `resources/img/agent-native-api.png`

## Concept to illustrate
The local shared daemon architecture, unified CLI context protection, and progressive two-layer AI-agent graph navigation API leading to a verified Abstract Knowledge Graph (AKG).

## Visual specification
- Clean, modern technical system diagram in landscape 16:9 layout on a crisp off-white background (`#FAFBFD`) with distinct architectural columns flowing left-to-right, crisp sans-serif text, monospace for commands and method names, high legibility, no clutter.
- Header: `AI-Agent Native Graph Navigation & Local Shared Daemon`
- Subtitle: `Zero-network local JSON-RPC 2.0 daemon shared across workspaces, with context-safe CLI and progressive two-layer navigation`
- **Left Column — Offline Build & Shared Local Daemon** (indigo/navy accent):
  - Top small box: `Governed YAML Catalog` → `data-ontology-graph-publish` → `Immutable Artifact (current-graph/)`
  - Main daemon box: `Shared Local Daemon (launchd on-demand)`
    - Bullet badges:
      - `Unix Socket: ~/.data-ontology-graph/graph.sock`
      - `Read-only & sessionless (JSON-RPC 2.0, api_version "1")`
      - `In-memory snapshot + static marisa-trie`
      - `Lazy pair derivation (no clique explosion)`
      - `Zero network, owner-only permissions`
- **Center Column — Unified Client CLI & Context Guard** (teal accent):
  - Arrow from Daemon Socket to `data-ontology-graph-client`:
    - `Stdlib-only fast start & auto-starts daemon`
    - `Responses ≤ 16 KB → inline JSON`
    - `Responses > 16 KB → auto-stash to temp file + compact summary pointer`
  - Multiple workspace/agent icons (Agent A, Agent B) sharing the same local daemon via `query-graph-api` skill.
- **Right Column — Progressive Two-Layer Navigation API (8 Read-Only Methods) → Verified AKG** (emerald & amber accents):
  - **Step 1: Logical Layer (Business Terms)**
    - `snapshot_info` · `search` · `get_entity_links` · `find_paths`
    - Pill highlight: `filter_report + relaxations guide next query`
  - Down arrow labeled `Resolve links to datasets`
  - **Step 2: Dataset Layer (Physical Joins & Fan-Out Control)**
    - `get_entity_definitions` · `get_dataset` · `get_dataset_edges` · `get_relationship`
    - Pill highlight: `view: auto (top-20 histogram > 200) · detail levels · stateless cursors · direct D<i>-D<j> lookup`
  - Down arrow labeled `Author & validate`
  - **Step 3: Two-Layer AKG Output**
    - `akg.json` (`logical` + `physical` + `comparisons` + `gaps`) → `data-ontology-graph-akg check / finalize`
