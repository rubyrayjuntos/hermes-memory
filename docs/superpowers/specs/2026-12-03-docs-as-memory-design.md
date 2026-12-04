# Docs as memory — design

**Status:** draft v0.1, 2026-12-03. Design only. Not approved.

**Builds on:** `src/hermes_memory/ingest.py` (the code indexer), the AGE labels declared in `sql/migrations/V1__vector_age.sql` and `sql/init/01_extensions.sql`, and graph-layer spec v0.5.1 decision 6 (AGE stays for the episodic flower and the code-ingest graph; no claims projection without a Cypher consumer). This spec adds a consumer: agent-facing query tools over a documentation graph. That is the justification for new labels.

**Out of scope for the product, named here anyway:** Hermes Agent core. The corpus may include a checkout of Hermes docs beside this repo's `docs/`. The plugin does not gain a dependency on Hermes internals.

## 1. Problem

Project documentation is ingested today as if it were source code that happens to end in `.md`. There is no section hierarchy, no heading identity, no config-key node, and no commit on the vertex. An agent that wants "what does `retrieval_mode` do" either greps the worktree or vector-searches a 4000-character chunk. Grep does not know which section defines the key. Vector search does not know that the section links to `config.py`.

Conversation claims are the wrong store for this. A doc paragraph is not a user assertion, it is not superseded when a newer chat disagrees, and it is not owner-scoped to a chat profile. It is versioned by git.

## 2. What code ingest already does

Checked against `src/hermes_memory/ingest.py` and `V1__vector_age.sql` on v1.0.1. This is the base the new graph attaches to. It is not a proposal.

**Walk and chunks.** `hermes-memory-ingest` walks a tree, skips `IGNORED_DIRS` and `BINARY_EXTENSIONS`, and accepts a fixed extension map. Markdown is language `"Documentation"`. Files hash with SHA-256 (`file_hash`). The hash is compared to a JSON sidecar (`load_state` / `save_state`), not to a property on the AGE vertex. Unchanged files skip. Chunks are ≤ 4000 characters, split on paragraphs then lines, with `''.join(chunks) == text`.

**Relational writes.** Each chunk is embedded at 768 dimensions and written to `doc_chunks` and `memory_entries` (`target = 'memory'`) under `agent_identity = "librarian"`. Metadata carries the relative path. `embed_model` and `embed_dim` are stamped. The first chunk's embedding is also what vector search returns for `memory_entries` / `doc_chunks` (see `Store.vector_search`).

**AGE writes.** Vertices, MERGE on a minimal key, then `SET` for other properties (AGE 1.6 has no `ON CREATE SET`):

| Label | Key | Properties actually set by ingest |
|---|---|---|
| `File` | `path` (repo-relative) | none beyond `path`. No hash, no language, no commit. |
| `Module` | `name` | `name`, derived by `module_for` (a path segment that is not a skip-dir, uuid, or hex). |
| `Dependency` | `name` | `name`, `kind` = `internal` if the target starts with `.`, `/`, or `@/`, else `external`. |

Edges: label `Imports`, from the `File` vertex to each `Dependency` vertex, at most 40 dependencies per file. Edge properties set by ingest: `weight` 1.0, `cosine` 0.80, `created_at` (the ingest clock, ISO). The label string is `Imports`, matching `create_elabel(..., 'Imports')`. It is not the all-caps `IMPORTS` some archived research notes use.

Dependency extraction (`extract_dependencies`):

- Python: `import` / `from ... import`, top-level module unless relative.
- TypeScript / JavaScript: `from '...'` and `require('...')`.
- Markdown: links whose target ends in `.py`, `.ts`, `.tsx`, `.js`, `.jsx`, `.md`, or `.sql`. A heading, a link to `.yaml`, and a link to a heading anchor are not nodes.

**Bridge.** `memory_chunk_nodes` links `memory_entries.id` and `doc_chunks.id` to the File and Module vertex ids, graph name from config. MERGE of vertices and edges is SAVEPOINT-wrapped per statement, batches of 50, inside a transaction. A failed statement rolls back to the savepoint and records an error. It does not abort the file.

**Labels that exist and that this ingest does not write.** `V1` also creates `Person`, `Project`, `Technology`, `Organization`, `Concept`, `Domain`, `Skill`, `Tool`, `Repo`, `Standard`, `Session`, `Turn`, and edges including `Implements`, `Deprecates`, `Mentions`, `GovernedBy`. `Mentions` has no `src/` MATCH that writes it (`docs/CORRECTIONS.md` #3). `Standard` is not produced by `ingest.py`. The Session/Turn flower is the conversation drain, a different writer.

**What a docs question cannot ask today.** "Which section documents `retrieval_mode`?", "what does this heading link to?", "which config keys does this file declare?", "which commit was this section ingested from?". Vector search can return a chunk. The graph cannot return a section.

## 3. Principles

1. **Compute-aware memory.** Parsing headings, links, symbols, and config keys is deterministic. No LLM extraction, no model tier, no per-file chat completion. Embeddings of chunks stay as they are (local ONNX). The new graph does not add a second embedder.
2. **A separate structure from conversational claims.** Doc nodes are not `claims` and do not enter the timeline. Re-ingesting a new commit updates the doc graph in place. It does not supersede a user's "I live in NYC." Spec 1's rule (pasted documents are not user-grounded) is the converse of this one: a doc ingested here is a doc, and a doc pasted into chat is still not a user claim.
3. **No supersession.** A replaced paragraph is the new text at that heading path for the new commit. The previous commit's bytes are git's job. This graph stores one current tree per `(repo, commit)` it was pointed at, not a validity interval.
4. **Link to the File graph that already exists.** A section that mentions a path MERGEs the same `File {path}` key ingest already uses, and draws an edge. It does not create a second file identity.
5. **AGE is justified here because there is a consumer.** The query tools in §4.4 are that consumer. They are not a claims projection.
6. **Tests first. Next free `V<N>` at merge** for the new labels. Compose init is first-boot only, so new labels have to be in a migration, not only in `sql/init/01_extensions.sql`. The migration also repeats them in a way that matches `V1`'s `duplicate_object` guard, and a follow-up may mirror them into init for new volumes. One migration is the source of truth for existing volumes.
7. **Owner.** Conversation tools stay owner-scoped. The doc graph is repository-scoped under the ingest identity `librarian`. A doc query does not return another profile's `conversations` rows. A conversation query does not need the doc graph to answer "where do I live."

## 4. Design

### 4.1 Nodes and edges

New labels, pre-declared with `create_vlabel` / `create_elabel` on an autocommit connection, then used with MERGE and SAVEPOINT, the same wrapper `ingest.py` uses.

| Label | MERGE key | Other properties |
|---|---|---|
| `Doc` | `repo`, `path` | `commit`, `title` (first heading or the filename), `lang` |
| `Section` | `repo`, `path`, `heading_path` | `commit`, `level`, `heading`, `ordinal` |
| `Symbol` | `repo`, `path`, `qualname` | `commit`, `kind` (`function` or `class` or `method`) |
| `ConfigKey` | `repo`, `key_path` | `commit`, `source_path` (the file that declared it) |

`heading_path` is the slash-joined heading stack (`Memory lifecycle and graph layer/Read path`). `key_path` is the YAML/TOML path (`hybrid_age.retrieval_mode`). `qualname` is `module.Class.method` when the parser can see the class, else the function name plus the path, so two `main` functions do not merge.

Edges, MERGE, no properties beyond `commit` unless listed:

| Edge | From | To |
|---|---|---|
| `HasSection` | `Doc` | `Section` |
| `NextSection` | `Section` | the next section in document order |
| `ParentSection` | `Section` | the containing heading |
| `LinksTo` | `Section` | `Doc` or `Section` (resolved relative links, including `#heading`) |
| `MentionsFile` | `Section` or `Symbol` | existing `File {path}` |
| `DefinesSymbol` | `Section` or `File` | `Symbol` |
| `DefinesConfig` | `Section` or `File` | `ConfigKey` |

A markdown link that `extract_dependencies` already turns into a `Dependency` stays a `Dependency`. `LinksTo` is additional and points at a `Doc`/`Section` when the target resolves inside the tree. Both can exist. They answer different questions.

### 4.2 Parsers

Pure functions, no model, no network.

- **Markdown.** ATX headings define sections. The body of a section is the slice until the next heading of the same or higher level. Links are markdown inline links and reference links. A link to a code path calls the same normalization `ingest` uses and MERGEs `File`. Fenced code is scanned for symbol-shaped lines only when the fence is tagged `python`, `yaml`, `yml`, or `toml`. Untagged fences are not scanned.
- **Python.** `def` and `class` at indentation the tokenizer can follow with the stdlib `ast` module, not a regex. Failures (syntax error) skip symbols for that file and still write the `File` node ingest already writes.
- **Config.** YAML and TOML mappings yield `ConfigKey` paths. Values are not stored. A value can be a secret. The key path and the file path are the record. JSON that is clearly a package manifest is out of scope for the first pass (no `ConfigKey` from `package.json`).

Commit: the ingest command takes `--commit`. If omitted, it runs `git rev-parse HEAD` in the tree and refuses if that fails. The value is written on every node and edge this pass MERGEs. A second pass at a new commit MERGEs the same keys and `SET`s `commit`. Nodes whose path disappeared are not deleted automatically in v0.1 of this design; a `--prune-missing` flag is a later change with a dry-run count. Silent delete is how a bad path wipes the graph.

### 4.3 What is not extracted

No entity linking of prose into `claims`. No "this section supersedes that claim." No LLM summary of a section. The chunk text and the embedding remain the body store, via the existing `doc_chunks` row. The section vertex stores `heading` and `heading_path` and the chunk bridge, not a second copy of the chapter. Bridge `memory_chunk_nodes` from the chunk to the `Section` vertex the same way ingest bridges a chunk to `File`.

### 4.4 Query tools

Four tools, same safety shape as Spec 8's `memory_get` / `memory_search`: server-side, parameterized Cypher or SQL, no raw query from the model, results passed through the existing escape/redaction render, a per-call cap, a per-turn cap.

| Tool | Arguments | Returns |
|---|---|---|
| `doc_section` | `path`, optional `heading` | the section's heading path, commit, and the chunk text already stored for it (one section, truncated to the injection cap's single-span budget) |
| `doc_links` | `path`, optional `heading` | outbound `LinksTo` and `MentionsFile` targets, ids and paths, no body |
| `doc_symbol` | `name` | `Symbol` matches (exact, then prefix), path, qualname, commit, at most 20 |
| `doc_config` | `key` | `ConfigKey` exact match on `key_path`, source path, commit, and the section that `DefinesConfig` if one exists |

These replace grep for "where is this key documented." They do not replace the editor. They do not run on the prefetch hot path. Prefetch stays the conversation memory path. The tools are available when the agent asks, the way `memory_get` is available. A config flag `doc_tools: false` is the default until the eval below passes, so a chat that has never ingested docs does not advertise tools that would return empty.

Cypher is assembled from constants and bound parameters the same way `ingest.py` builds MERGE statements (`age_str`, `check_label`). No string concatenation of the user argument into the query body.

### 4.5 Corpus

First corpus: this repo, `docs/**/*.md` plus the config examples the parser can see (`pyproject.toml`, and `config.py`'s schema fields as `ConfigKey`s only where a declarative schema exists — `CONFIG_SCHEMA_FIELDS` — not by executing Python). Second corpus, separate `--repo` name: a Hermes docs checkout the operator passes as a path. The tool qualifies results by `repo` so the two trees do not merge on a shared relative path like `docs/README.md`.

## 5. Migration and rollout

`V<N>__doc_graph_labels.sql` calls `create_vlabel` / `create_elabel` with the V1 duplicate-object guard for `Doc`, `Section`, `Symbol`, `ConfigKey`, `HasSection`, `NextSection`, `ParentSection`, `LinksTo`, `MentionsFile`, `DefinesSymbol`, `DefinesConfig`. No conversational table changes.

Ingest of a repo is an operator command (`hermes-memory-ingest` gains a docs pass, or a sibling command that shares the MERGE helper). It refuses a DSN whose database is `hermes_memory` on port 5450 or the installed database on 5452 unless the operator passed a flag this spec does **not** add. Eval ingest uses a throwaway `*_eval` database. The design does not ingest into the owner's live database.

Rollback: `doc_tools: false` hides the tools. The vertices can remain. Dropping labels is not the rollback (AGE label drops are not how this repo rolls back).

## 6. Test plan

Pure, on fixtures under `tests/fixtures/`:

- A markdown file with two headings and a link to `src/hermes_memory/config.py` yields one `Doc`, two `Section`s, one `ParentSection`, one `LinksTo` or `MentionsFile` whose path is that file, and heading paths that include the parent.
- A YAML block `hybrid_age: { retrieval_mode: vector }` yields `ConfigKey` `hybrid_age.retrieval_mode` and does not yield a node whose property is `vector` (values are not stored).
- A Python file with a syntax error yields a `File` and zero `Symbol`s, and does not raise out of the parser.
- Re-parsing the same file at a new commit keeps one `Section` per heading path and updates `commit` (MERGE, not a second vertex). The test asserts a count of 1.
- A secret-like string in a config **value** never appears in the serialized graph properties. Keys may.

Database, `*_eval` only:

- After ingesting `tests/fixtures/sample_repo`, `doc_config("hybrid_age.retrieval_mode")` resolves if that fixture contains the key; if it does not, add a minimal fixture file in the test, not a live config.
- `doc_section` for a path outside the repo returns empty, not another repo's file.
- A conversation row for owner B is not in the tool payload.
- Cypher still runs under SAVEPOINT: a bad MERGE in one file does not abort the next file's transaction (the existing ingest behavior, re-tested for the new labels).

No LLM call is reachable from these tests. A test that mocks the embedder asserts the docs pass does not call it for Symbol/ConfigKey rows (chunks keep the existing embed path).

## 7. Open questions

1. Should `--prune-missing` exist in the first implementation, or is a stale section at an old path acceptable until a human deletes it? This draft leaves prune out.
2. Is `librarian` the right identity for a second repo (Hermes docs), or does each repo get its own `agent_identity` so vector search of one corpus cannot outrank the other? This draft uses one identity and a `repo` property. Vector search today does not filter on that property. Until it does, mixing two corpora in one `memory_entries` table will mix their chunks in prefetch. The safe first ingest is this repo alone. Hermes docs wait until `vector_search` can take a repo filter. That filter is a small follow-up, and it is the reason the second corpus is not in the first milestone.
3. Config keys from `CONFIG_SCHEMA_FIELDS` duplicate keys parsed from an example YAML. MERGE on `key_path` makes that one node. Confirm one node with two `DefinesConfig` edges is the desired shape (this draft: yes).
4. Heading identity changes when a heading is renamed. That is a new `heading_path` and an orphan old section under the no-prune rule. Acceptable for v0.1?

## Changelog

| Version | Created | Modified | Author | Notes |
|---|---|---|---|---|
| 0.1 | 2026-12-03 | 2026-12-03 | Cursor cloud agent | Documents the existing File/Module/Dependency/Imports ingest, then a deterministic Doc/Section/Symbol/ConfigKey graph and four query tools. No LLM, no supersession. |
