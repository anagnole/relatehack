# Relate: what the resources tab points to, read 7 Dec 2026

The Devpost resources tab has four links and nothing else: https://relatedb.ai, https://relatedb.ai/docs/get-started/install, https://github.com/relatedb/relate and https://github.com/jexp/relate-ideas. Notes below are from the two GitHub READMEs (via `gh api`) and the install page. Nothing was installed.

## Relate (github.com/relatedb/relate)

- Rust, Apache-2.0, 756 stars, pushed 7 Dec 2026, so it is moving daily. Expect breakage; the rules say features are experimental.
- Embedded in-memory property graph, Cypher (openCypher TCK as the floor, "Cypher 25"). A graph is a single `.rl` file, a directory, a markdown folder, or pure in-memory. Durable through a WAL plus Parquet checkpoints.
- Scope limits it states itself (`docs/limitations.md`): working set fits in memory, one graph per store, one user or agent per process. Not a warehouse, analytics engine or multi-tenant server.
- Install: `curl -sSfL https://relatedb.ai/install.sh | bash` (to `~/.local/bin`), Homebrew, `pip install relate-db`, `npm install @relate/relate` (Node 18+), Rust crate, WASM npm package. `relate skill install` teaches detected coding agents (Claude Code, Cursor, Codex, Gemini CLI, Copilot) the CLI and dialect.
- CLI: `relate "RETURN 1 + 2 AS sum"` for in-memory, `relate -d ./store "..."` for a persistent store, JSON output for scripts, interactive shell.
- Python: `relate.connect(":memory:" | "./dir" | "x.rl")`, `db.execute(cypher, params)`, `execute_arrow()` for pandas or Polars, `relate.viz.to_visualization_graph` with `neo4j-viz` for an interactive graph in Jupyter.
- Node: `Database.open("./dir").connect().query(...)`.
- Markdown mode: every node is a note, relationships are `[[wikilinks]]` in frontmatter, so the store opens in Obsidian and diffs in git. A good fit for "persistent store judges can inspect".
- Server: `relate serve --database ./store --bolt 7687 --http 7474 --mcp 7475`, one process, one store, token printed at startup, loopback by default. Neo4j drivers and neo4j-browser work over Bolt; MCP is streamable HTTP.
- Features: vector properties and `CREATE VECTOR INDEX` with a `SEARCH` clause, hybrid vector plus full-text, geospatial points and R-tree indexes, `EXPLAIN`/`PROFILE`, `LOAD CSV`, `pull`/`push` to Neo4j, `--read-only=live` to follow another process's writes.

## Relate Ideas (github.com/jexp/relate-ideas)

An idea vault by Michael Hunger (one of the judges) that is itself a Relate markdown store: 384 nodes and 1,876 relationships across Project, Research, Technology, Company, Person and Category. One markdown file per idea under `Project/`.

Sections: Learn and Teach; Investigate and Expose; Your Digital Life as a Graph; Software and Code Intelligence; Cybersecurity; Agent Infrastructure; Science and Humanities; Narratives and Fandom; Wikis, Knowledge and Semantic Web; Maps and the Physical World; Data Transformation and Import; Interop, Sync and Distribution; Visualization and Rendering; Use-Case Gallery; Authoring and Projection; Play, Games and Simulation; Meta: Graphs about Graphs.

Agent Infrastructure examples: on-device agent graph store, graph-native agent memory, agent trace warehouse, the judgment ledger, skills as graphs, agent handoff object, tools as graphs, a graph-walking agent cursor (`next_hop` as the MCP tool instead of free-form Cypher), in-browser knowledge extraction with WASM Relate plus web-llm, chat-native queries over a shared store.
