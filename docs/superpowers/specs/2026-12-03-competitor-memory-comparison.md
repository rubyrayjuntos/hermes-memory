# Competitor memory systems — source-grounded comparison

**Status:** draft v0.1, 2026-12-03. Notes, not a design to implement. No competitor code is copied into this repo.

**Guiding principle: compute-aware memory.** Spend a model call only where and when a question needs it. Deterministic extraction first. Cheap retrieval wide. A model at query time only for question types that need one, then cache the typed result. A general LLM on every ingested turn is the cost these systems mostly pay and the cost hermes-memory should not copy.

**How this was checked.** Public repositories were cloned into `/tmp/memsrc` on the writing machine, outside the hermes-memory tree. Nothing from those trees is committed here. Each section cites `file:line` at the pinned SHA via a GitHub blob URL. Quotes are short and only where a claim needs the project's own words. Papers are used for published benchmark numbers only. A number that is not in the cited file or paper is marked unknown. No LongMemEval figure below is an estimate.

**Licenses.** Every top-level `LICENSE` read here is Apache-2.0 or MIT. Neither is copyleft. A search of `cognee/licenses` for GPL, AGPL, LGPL, and MPL matched nothing. Transitive dependencies were not audited. Confirm a license again before vendoring.

## 1. Feature matrix

"LLM calls / turn" means calls on the write path of one ingested message or episode, as the code is structured. It is not a measured token bill. Tokens per turn and per query are unknown unless a paper table is cited in the benchmark column. Query-time answer-model tokens are not the memory system's retrieval cost.

| System | Pinned SHA | License | LLM calls on write | What is stored | Temporal | Retrieval channels | Graph at query time | Aggregation | Small models already | Local / offline |
|---|---|---|---|---|---|---|---|---|---|---|
| mem0 OSS | [`cae3d8cd`](https://github.com/mem0ai/mem0/commit/cae3d8cda89437863e047a311688d7f44cceef60) | Apache-2.0 | 1 structured call per `add` when `infer=True` (default); 0 when `infer=False` | fact strings in a vector store, plus an optional expiration date | `timestamp` / `reference_date` raise; they are platform-only | vector, threshold 0.1, top_k 20; rerank off unless configured | not in `mem0/memory/main.py` (no `graph` match) | none | optional HF reranker, default name `BAAI/bge-reranker-base`; also Cohere, an LLM reranker, sentence-transformers | yes if the embedder and LLM are local; default LLM is not pinned to local |
| Graphiti | [`736cc2a1`](https://github.com/getzep/graphiti/commit/736cc2a1bf96a375242c94d2642b5ecb1b1fe1e2) | Apache-2.0 | at least extract-nodes and extract-edges, plus resolution; count is not a constant | episode, entity nodes, edges with `valid_at` / `invalid_at` | bi-temporal as the README describes it; edges carry both bounds | BM25, cosine, BFS; RRF, MMR, episode-mention, node-distance, or a cross-encoder | yes, the search walks the graph | none found | the default "cross encoder" is `gpt-4.1-mini`, an LLM, not a local encoder | graph DB can be embedded (Relate); extraction defaults to OpenAI |
| Letta (current `main`) | [`8816d3a8`](https://github.com/letta-ai/letta/commit/8816d3a8516893bfdc0fa14bfb1235226012e295) | Apache-2.0 | no memory implementation in this tree | README says the code moved | unknown from this tree | unknown from this tree | unknown from this tree | unknown from this tree | none in this tree | the README points at `letta-code` |
| Letta archive (V1 server) | [`56ba9c25`](https://github.com/letta-ai/letta/commit/56ba9c25552605eec89de8ed3dc6394b625c1993) | Apache-2.0 | no separate extractor; the agent loop is the LLM and it chooses tool calls | core-memory blocks (strings) and archival passages | archival search accepts `start_datetime` / `end_datetime` (created-at filter, not a fact validity interval) | semantic search over archival passages; tags | none in the tool executor | none | none in the insert/search path read | yes, self-hosted; the model is whatever the agent is configured with |
| letta-code (current product) | [`aad74244`](https://github.com/letta-ai/letta-code/commit/aad742445680a529fede1773b37c65cee93abc0a) | Apache-2.0 | no extractor in the file read | memory blocks stamped onto agent create | unknown | unknown in the file read | unknown | unknown | none in that file | local MemFS is a capability flag |
| LangMem | [`4beb9c36`](https://github.com/langchain-ai/langmem/commit/4beb9c36a40953f09357e5b2dd62ecc726f22d13) | MIT | 1 extractor invoke per manager call (trustcall) | schema objects in a LangGraph store | not a validity interval; profiles overwrite | store semantic search; optional query-generation LLM | no graph query in the manager read | none | none; the model is a chat model | the core API has no DB; a local store is the caller's |
| Cognee | [`f63e43e4`](https://github.com/topoteretes/cognee/commit/f63e43e4bc7df671ed3ca32a3dc4cdec616fb805) | Apache-2.0 | 1 structured LLM call per chunk on the default graph extractor; GLiNER is an alternate path | documents, chunks, graph entities | `TEMPORAL` reranks by time; the question's window is extracted by an LLM | vector, BM25 (`CHUNKS_LEXICAL`), graph completion, temporal, broad | yes for graph and hybrid strategies | `BROAD` answers counts from the whole dataset or from SQL an LLM writes | optional `gliner2` extractor | yes: embedded databases are documented; default extraction is still an LLM |
| A-MEM | [`f9a173de`](https://github.com/WujiangXu/AgenticMemory/commit/f9a173dec325d84fcc97e7828775c7b241c33466) | MIT | 2 per note: analyze, then evolve | notes with keywords, context, tags, links | a timestamp on the note; no validity interval | cosine plus BM25 (`rank_bm25`), alpha 0.5 | links are neighbor ids, not a query engine | none | `all-MiniLM-L6-v2` via sentence-transformers | the retriever is local; note construction calls OpenAI or Ollama |
| Memobase | [`358c16bb`](https://github.com/memodb-io/memobase/commit/358c16bbc6d687937d79bc2f984a11c3be8da901) | Apache-2.0 | 1 `llm_complete` in `extract_topics` | user-profile facts merged by topic | not in the extract function read | embedding is optional (OpenAI, Jina, or Ollama) | not in the extract function | merge is string concatenation, not a sum | none; the extractor is the chat LLM | Ollama is an allowed embedding provider |
| MemOS | [`3a16e5fe`](https://github.com/MemTensor/MemOS/commit/3a16e5fe3048a209f722806f4123fa2e533588fd) | Apache-2.0 | 1 `extractor_llm.generate` per `GeneralTextMemory.extract` | key/value/tags in a vector DB | `updated_at` is processing time | vector search, score sort | not in `general.py` | none | embedder is pluggable, including Ollama in tests | yes when both factories are Ollama |
| Supermemory | [`2f1f56f7`](https://github.com/supermemoryai/supermemory/commit/2f1f56f74d374da15851a31b71c0b7e9a63d0cc7) | MIT | not found in this tree; the tool text says background post-processing | a document queued for extraction | unknown | a tool option `rerank`: `none`, `order`, or `aggregate` | not found | the word "aggregate" is a rerank mode, not a SQL sum | not found | the open tree is an SDK; extraction looks hosted |

Tokens per ingested turn: **unknown** for every row. No pinned file states a token budget per message. Tokens per query: **unknown** in code. Published context sizes, where a paper states them, are in §3.

## 2. Per system

### 2.1 mem0

Write path, `Memory.add` ([main.py:760](https://github.com/mem0ai/mem0/blob/cae3d8cda89437863e047a311688d7f44cceef60/mem0/memory/main.py#L760)). `infer` defaults to `True`. The docstring says an LLM then "extract[s] key facts" and decides add, update, or delete ([main.py:790](https://github.com/mem0ai/mem0/blob/cae3d8cda89437863e047a311688d7f44cceef60/mem0/memory/main.py#L790)). `timestamp` raises; the error text calls it platform-only ([main.py:817](https://github.com/mem0ai/mem0/blob/cae3d8cda89437863e047a311688d7f44cceef60/mem0/memory/main.py#L817)).

`_add_to_vector_store` ([main.py:881](https://github.com/mem0ai/mem0/blob/cae3d8cda89437863e047a311688d7f44cceef60/mem0/memory/main.py#L881)): with `infer=False`, each non-system message is embedded and stored raw, and there is no LLM call. With `infer=True` the function embeds the parsed messages, retrieves the top 10 existing memories, and makes **one** `llm.generate_response` ([main.py:942](https://github.com/mem0ai/mem0/blob/cae3d8cda89437863e047a311688d7f44cceef60/mem0/memory/main.py#L942), call at [main.py:958](https://github.com/mem0ai/mem0/blob/cae3d8cda89437863e047a311688d7f44cceef60/mem0/memory/main.py#L958)). The comment in that function calls it "Phase 2: LLM extraction (single call)". The prompt is `ADDITIVE_EXTRACTION_PROMPT` plus the existing memories, so the update decision is inside that one call rather than a second call per fact. A procedural-memory branch calls `generate_response` separately ([main.py:2028](https://github.com/mem0ai/mem0/blob/cae3d8cda89437863e047a311688d7f44cceef60/mem0/memory/main.py#L2028)). `FACT_RETRIEVAL_PROMPT` still exists in [configs/prompts.py:15](https://github.com/mem0ai/mem0/blob/cae3d8cda89437863e047a311688d7f44cceef60/mem0/configs/prompts.py#L15).

Read path, `search` ([main.py:1393](https://github.com/mem0ai/mem0/blob/cae3d8cda89437863e047a311688d7f44cceef60/mem0/memory/main.py#L1393)): vector search, default `top_k=20`, `threshold=0.1`, `rerank=False`. `reference_date` raises as platform-only. Rerank runs only when the caller passes `rerank=True` and a reranker was configured ([main.py:1513](https://github.com/mem0ai/mem0/blob/cae3d8cda89437863e047a311688d7f44cceef60/mem0/memory/main.py#L1513)). Providers include Hugging Face, whose default model string is `BAAI/bge-reranker-base` ([huggingface_reranker.py:40](https://github.com/mem0ai/mem0/blob/cae3d8cda89437863e047a311688d7f44cceef60/mem0/reranker/huggingface_reranker.py#L40)), plus Cohere, an LLM reranker, sentence-transformers, and ZeroEntropy. There is no `graph` string in `mem0/memory/main.py`. A Neo4j notebook lives under `examples/graph-db-demo/`. The paper's Mem0g graph is not this OSS write path.

No COUNT/SUM. No NER model.

Published numbers are LoCoMo, from Chhikara et al., [arXiv:2504.19413](https://arxiv.org/abs/2504.19413) (the ECAI version's tables were read via the ResearchGate HTML). They are not LongMemEval. Overall judge score J: Mem0 66.88, Mem0g 68.44. Stored-memory size on that benchmark: 1,764 tokens (Mem0) and 3,616 (Mem0g). Search latency Mem0 p50 0.148 s, p95 0.200 s. Those are the paper's figures, not measurements of SHA `cae3d8cd`. The paper describes a per-fact update tool-call; this SHA folds extraction and the update decision into one call. Do not treat the paper's call pattern as this tree's.

### 2.2 Graphiti (Zep's open graph library)

Write path. `add_episode` admits the raw episode, then `analyze_episode` ([phases.py:606](https://github.com/getzep/graphiti/blob/736cc2a1bf96a375242c94d2642b5ecb1b1fe1e2/graphiti_core/ingestion/phases.py#L606)). That function calls `extract_nodes` ([node_operations.py:76](https://github.com/getzep/graphiti/blob/736cc2a1bf96a375242c94d2642b5ecb1b1fe1e2/graphiti_core/utils/maintenance/node_operations.py#L76)), optional attribute extraction, `resolve_extracted_nodes`, and `_extract_and_resolve_edges`. `extract_edges` ([edge_operations.py:139](https://github.com/getzep/graphiti/blob/736cc2a1bf96a375242c94d2642b5ecb1b1fe1e2/graphiti_core/utils/maintenance/edge_operations.py#L139)) sends one structured prompt (`extract_edges.edge`) and parses `valid_at` / `invalid_at` off the model output ([edge_operations.py:314](https://github.com/getzep/graphiti/blob/736cc2a1bf96a375242c94d2642b5ecb1b1fe1e2/graphiti_core/utils/maintenance/edge_operations.py#L314)). Resolution and invalidation are further LLM prompts (dedupe prompts are imported beside extract). The exact call count per episode depends on how many nodes and candidate edges the resolver sees. It is more than one, and it is not published as a fixed integer. Tokens per episode: unknown.

Read path. `search` ([search.py:98](https://github.com/getzep/graphiti/blob/736cc2a1bf96a375242c94d2642b5ecb1b1fe1e2/graphiti_core/search/search.py#L98)) runs edge, node, episode, and community searches. The default recipe uses BM25 and cosine, fused with RRF ([search_config_recipes.py:33](https://github.com/getzep/graphiti/blob/736cc2a1bf96a375242c94d2642b5ecb1b1fe1e2/graphiti_core/search/search_config_recipes.py#L33)). Other recipes swap in MMR, node distance, episode-mention counts, or a cross-encoder. The cross-encoder client that ships is `OpenAIRerankerClient`, `DEFAULT_MODEL = 'gpt-4.1-mini'` ([openai_reranker_client.py:32](https://github.com/getzep/graphiti/blob/736cc2a1bf96a375242c94d2642b5ecb1b1fe1e2/graphiti_core/cross_encoder/openai_reranker_client.py#L32)). That reranker is another LLM call, not a local MiniLM. BM25 here is a real search method name in their config enum, implemented in their graph backends, not Postgres `ts_rank`.

No aggregation operator. Supersession is invalidating an edge by setting `invalid_at` and `expired_at` during resolve ([edge_operations.py:774](https://github.com/getzep/graphiti/blob/736cc2a1bf96a375242c94d2642b5ecb1b1fe1e2/graphiti_core/utils/maintenance/edge_operations.py#L774)).

The README at this SHA (fetched as raw `README.md` during this writing) says hybrid retrieval is "semantic embeddings, keyword (BM25), and graph traversal" "without reliance on LLM summarization." That sentence matches the RRF recipe. It does not match the cross-encoder recipe, which calls `gpt-4.1-mini`.

Published LongMemEval-S numbers are from the Zep paper, Rasmussen et al., [arXiv:2501.13956](https://arxiv.org/abs/2501.13956), Tables 2 and 3, not from this SHA. Full-context vs Zep: gpt-4o-mini 55.4% vs 63.8%; gpt-4o 60.2% vs 71.2%. Average context tokens in that table: 115k vs 1.6k. Latency: 31.3 s vs 3.20 s (mini), 28.9 s vs 2.58 s (gpt-4o). Question-type rows (gpt-4o, full-context vs Zep): multi-session 44.3% vs 57.9%; temporal 45.1% vs 62.4%; knowledge-update 78.2% vs 83.3%; single-session-user 81.4% vs 92.9%; single-session-assistant 94.6% vs 80.4%. Those baselines are the paper's own full-context runs, not the LongMemEval paper's original table, and not the in-progress hermes-memory run.

### 2.3 Letta

`letta-ai/letta` at `8816d3a8` contains a README and no Python. The README says the current source is [`letta-ai/letta-code`](https://github.com/letta-ai/letta-code) and that the V1 server is the [`archive`](https://github.com/letta-ai/letta/tree/archive) branch. Citing `main` as if it still contained MemGPT's memory tools would be wrong.

Archive `56ba9c25`. The tool schema `archival_memory_search` ([base.py:194](https://github.com/letta-ai/letta/blob/56ba9c25552605eec89de8ed3dc6394b625c1993/letta/functions/function_sets/base.py#L194)) says search is "by meaning, not exact keyword matching" and accepts tag filters and a created-at window. The function body raises `NotImplementedError`; the executor is [core_tool_executor.py:278](https://github.com/letta-ai/letta/blob/56ba9c25552605eec89de8ed3dc6394b625c1993/letta/services/tool_executor/core_tool_executor.py#L278), which calls `search_agent_archival_memory_async`. Insert ([core_tool_executor.py:307](https://github.com/letta-ai/letta/blob/56ba9c25552605eec89de8ed3dc6394b625c1993/letta/services/tool_executor/core_tool_executor.py#L307)) stores the string the agent passed. Core memory is an in-context string: append and replace edit a block ([core_tool_executor.py:319](https://github.com/letta-ai/letta/blob/56ba9c25552605eec89de8ed3dc6394b625c1993/letta/services/tool_executor/core_tool_executor.py#L319)). There is no per-message fact extractor and no small NER model. The LLM cost is the agent turn that decided to call the tool. Calls per ingested message: unknown, because the agent may call zero tools or several.

`letta-code` at `aad74244` stamps a default memory block onto agent creation ([memory-filesystem.ts:149](https://github.com/letta-ai/letta-code/blob/aad742445680a529fede1773b37c65cee93abc0a/src/agent/memory-filesystem.ts#L149)). No extractor was read there.

The Zep paper says its authors could not get MemGPT to answer LongMemEval. No Letta-authored LongMemEval number was found. A-MEM's LoCoMo table reports a MemGPT token length near the full conversation (about 16,977). That is A-MEM's measurement of their baseline, not Letta's.

### 2.4 LangMem

`create_memory_manager` ([extraction.py:536](https://github.com/langchain-ai/langmem/blob/4beb9c36a40953f09357e5b2dd62ecc726f22d13/src/langmem/knowledge/extraction.py#L536)) builds a trustcall extractor over a chat model. `MemoryStoreManager.ainvoke` ([extraction.py:1006](https://github.com/langchain-ai/langmem/blob/4beb9c36a40953f09357e5b2dd62ecc726f22d13/src/langmem/knowledge/extraction.py#L1006)) optionally asks an LLM for search queries (`query_gen`), then calls `store.asearch`. Without `query_gen` it searches dilated windows of the conversation. Results are sorted by the store's score. There is no graph walk, no BM25 in this file, and no aggregate. The conceptual guide ([langchain-ai.github.io/langmem](https://langchain-ai.github.io/langmem/concepts/conceptual_guide/)) describes semantic, episodic, and procedural memory, and says formation can be on the hot path or in the background. Tokens per turn: unknown. No LongMemEval number is in the guide. Mem0's paper reports a LangMem LoCoMo judge score (J 58.10) and a search p50 of 17.99 s. Those are Mem0's measurements.

### 2.5 Cognee

Default graph extraction is one structured LLM call per chunk. `extract_graph_from_data` ([extract_graph_from_data.py:235](https://github.com/topoteretes/cognee/blob/f63e43e4bc7df671ed3ca32a3dc4cdec616fb805/cognee/tasks/graph/extract_graph_from_data.py#L235)) maps `extract_content_graph` over chunks. That function's docstring says "one structured-output LLM call" ([extract_content_graph.py:18](https://github.com/topoteretes/cognee/blob/f63e43e4bc7df671ed3ca32a3dc4cdec616fb805/cognee/infrastructure/llm/extraction/knowledge_graph/extract_content_graph.py#L18)); the call is `LLMGateway.acreate_structured_output` at line 56. Temporal hints are rendered into the prompt. Tokens per chunk: unknown.

An alternate extractor exists: `cognee/tasks/graph/gliner_demo/`, including a remote GLiNER2 adapter. It is not the default path above. This is the one cloned system that already runs a small NER-style model for graph extraction, and it is optional.

Search types are declared in [SearchType.py:16](https://github.com/topoteretes/cognee/blob/f63e43e4bc7df671ed3ca32a3dc4cdec616fb805/cognee/modules/search/types/SearchType.py#L16). `search()` defaults to `HYBRID_COMPLETION` (vector passages plus entity neighborhoods, then an LLM answer). `CHUNKS_LEXICAL` is BM25. `TEMPORAL` reranks hybrid results by a time window the LLM extracts. `BROAD` is the aggregation strategy: "questions over a whole dataset (counts, totals, lists)"; it answers from the whole store when it fits, "otherwise through an LLM-written SQL query". `CODE` is deterministic over a code graph. Several graph strategies spend extra LLM calls (chain-of-thought, decomposition, summary). `recall()` has an LLM-free rule table that can pick `BROAD` for a "how many" question, but the `BROAD` implementation as documented still uses an LLM to write SQL when the dataset does not fit the prompt.

The docs home ([docs.cognee.ai](https://docs.cognee.ai/)) says the open engine runs on your machine with embedded databases. No LongMemEval number was found in the files read. Do not copy blog scores.

### 2.6 A-MEM

`MemoryNote.analyze_content` ([memory_layer.py:352](https://github.com/WujiangXu/AgenticMemory/blob/f9a173dec325d84fcc97e7828775c7b241c33466/memory_layer.py#L352)) sends the note text to an LLM for keywords, a one-sentence context, and tags. `add_note` ([memory_layer.py:777](https://github.com/WujiangXu/AgenticMemory/blob/f9a173dec325d84fcc97e7828775c7b241c33466/memory_layer.py#L777)) builds that note, then `process_memory` → `_evolve` ([memory_layer.py:828](https://github.com/WujiangXu/AgenticMemory/blob/f9a173dec325d84fcc97e7828775c7b241c33466/memory_layer.py#L828)), a second LLM call that decides links and rewrites neighbor context and tags. That is two LLM calls per added note, plus the embedding. Evolution failure stores the note unevolved.

Retrieval is local and cheap. `HybridRetriever` defaults to `all-MiniLM-L6-v2` and `alpha=0.5` ([memory_layer.py:457](https://github.com/WujiangXu/AgenticMemory/blob/f9a173dec325d84fcc97e7828775c7b241c33466/memory_layer.py#L457)), combining `BM25Okapi` with cosine. `SimpleEmbeddingRetriever.search` ([memory_layer.py:639](https://github.com/WujiangXu/AgenticMemory/blob/f9a173dec325d84fcc97e7828775c7b241c33466/memory_layer.py#L639)) is cosine only. No graph query language, no SUM, no validity window. The timestamp is when the note was added.

The paper ([arXiv:2502.12110](https://arxiv.org/abs/2502.12110)) evaluates LoCoMo, not LongMemEval (`longmem` does not occur in the HTML). The HTML table conversion was messy, so category F1 cells are not re-typed here. The paper's Table 1 is the primary source. The HTML row for A-MEM with GPT-4o-mini shows an average token length of 2,520 against 16,910 for the full-conversation baseline. Mem0's Table 1 cites A-MEM and prints single-hop F1 27.02, multi-hop 12.14, open-domain 44.65, temporal 45.85. Prefer the A-MEM PDF if those two tables disagree.

### 2.7 Memobase

`extract_topics` ([extract.py:26](https://github.com/memodb-io/memobase/blob/358c16bbc6d687937d79bc2f984a11c3be8da901/src/server/api/memobase_server/controllers/modal/chat/extract.py#L26)) calls `llm_complete` once, parses profile facts, and merges facts that share a topic by appending memo strings ([extract.py:15](https://github.com/memodb-io/memobase/blob/358c16bbc6d687937d79bc2f984a11c3be8da901/src/server/api/memobase_server/controllers/modal/chat/extract.py#L15)). That merge is not a numeric sum. Config ([env.py](https://github.com/memodb-io/memobase/blob/358c16bbc6d687937d79bc2f984a11c3be8da901/src/server/api/memobase_server/env.py)) defaults the embedding model to `text-embedding-3-small`, dimension 1536, and allows `openai`, `jina`, or `ollama`. No reranker, NER, or graph query was in the extract path. Tokens: unknown. No LongMemEval number was found in this file.

### 2.8 MemOS

`GeneralTextMemory.extract` ([general.py:45](https://github.com/MemTensor/MemOS/blob/3a16e5fe3048a209f722806f4123fa2e533588fd/src/memos/memories/textual/general.py#L45)) fills `SIMPLE_STRUCT_MEM_READER_PROMPT` with the conversation and calls `extractor_llm.generate` once. It stores `value`, `key`, `tags`, and `updated_at` set to `datetime.now()` (processing time, not the event time in the text). `add` embeds and inserts into a vector DB. `search` ([general.py:121](https://github.com/MemTensor/MemOS/blob/3a16e5fe3048a209f722806f4123fa2e533588fd/src/memos/memories/textual/general.py#L121)) embeds the query and sorts by vector score. No graph, no BM25, no aggregate, no small NER. The test suite constructs this class with Ollama factories, so a local LLM is a supported configuration, not the only one. Tokens: unknown. No LongMemEval number was read from this tree.

### 2.9 Supermemory

The pinned tree is an SDK and app shell. The tool description in [tools-descriptions.ts](https://github.com/supermemoryai/supermemory/blob/2f1f56f74d374da15851a31b71c0b7e9a63d0cc7/packages/tools/src/tools-descriptions.ts) says a document "is queued immediately" and "Supermemory post-processes it in the background (chunking, embedding, indexing) and extracts profile memories automatically." The extractor that would show calls per document was not in the files searched. A VoltAgent option names `rerank` as `"none" | "order" | "aggregate"` ([packages/tools/src/voltagent/index.ts](https://github.com/supermemoryai/supermemory/blob/2f1f56f74d374da15851a31b71c0b7e9a63d0cc7/packages/tools/src/voltagent/index.ts)). "Aggregate" there is a rerank mode. Treat write-path call counts, the fact schema, and any benchmark as unknown for this SHA.

## 3. What hermes-memory should adopt, skip, or do differently

Adopt the shape, not the bill.

- **Adopt Graphiti's retrieval shape, in Postgres.** BM25 plus vectors plus RRF, with MMR as a diversifier, is already the graph-layer spec's fusion, and Graphiti's code shows the lexical arm is a first-class search method rather than a prompt trick. hermes-memory's lexical spec uses `tsvector` / `ts_rank_cd` on the served vector path, behind a flag. Do not adopt their cross-encoder until it is a local ONNX model. Theirs is `gpt-4.1-mini`.
- **Adopt A-MEM's and Mem0's optional local rankers as evidence that a 20M-parameter encoder is enough to mix with BM25.** A-MEM's default embedder is MiniLM-L6. Mem0's HF reranker is off by default and names `bge-reranker-base`, which is the wrong default for a 4 GB GPU (see the Phase 2 notes). Prefer the smaller encoder, and prefer not running it on every lookup.
- **Adopt Cognee's `CODE` idea for docs-as-memory:** a deterministic graph over a repository, queried by tools, with no LLM. Skip Cognee's default, which is still one LLM call per chunk.
- **Adopt Letta's split between a small always-in-context block and a searched archive** only where Spec 8 already did (tiered pointers plus `memory_get`). Do not adopt agent-driven memory edits as the way facts are written. The agent is the expensive model.

Skip:

- Per-turn or per-episode LLM extraction as the way to get counts. Graphiti, Cognee's default, Mem0's default `infer=True`, A-MEM, Memobase, and MemOS all spend a general model before any question is asked. The LongMemEval misses that motivated these specs are aggregation and missing retrieval, and the complete-evidence remainder was small. Paying an LLM for every turn does not fix a turn the retriever never returns, and it spends money on turns no question will aggregate.
- Cognee `BROAD`'s LLM-written SQL. The aggregate should be a fixed, parameterized statement (typed-fact spec), not a model that invents a query.
- Mem0's platform-only temporal API as a design. Validity belongs in the table the OSS process can read. hermes-memory already has `valid_from` / `valid_to` on claims.
- Copying any of these trees. Licenses above are permissive, and this document does not vendor them.

Do differently:

- Rules write quantity rows at ingest for free. SQL computes the sum at answer time. A model runs only when a count/sum/temporal/latest question still has no rows, over the retrieved spans, and the rows are cached (retrieval-widening spec §3.4). That is the inversion of every write path above except Mem0's `infer=False`, which stores raw text and still cannot add.
- Keep one clock (event time). Graphiti's edge invalidation is the idea worth keeping, and v0.5.1 already rebuilds intervals. Do not add a second clock to match the word "bi-temporal" (`docs/CORRECTIONS.md` #7).
- Do not quote the in-progress hermes-memory slice (181 of 500, different answer model, zero temporal questions in the slice) next to Zep's 71.2% as if they were the same measurement.

## 4. Better than the state of the art, under our constraints

Constraints: local-first, cheap, Postgres only (pgvector and AGE already in the process), ONNX already used for `nomic-embed-text-v1.5`. No new graph database. The 300 ms prefetch budget still binds any path that does not call a model.

These are proposals. None is a claim that hermes-memory already beats Zep's published number.

### 4.1 Query-time lazy extraction

Detect an aggregate or temporal question, retrieve wide with vector plus lexical search, run one extraction pass over those candidate turns, compute in SQL, write the typed rows back with the set of span ids that were scanned.

Pros. Cost follows questions, not turns. A second ask of the same spans is free. Mem0, Graphiti, Cognee, and A-MEM pay the model even when no question arrives. The cache is the same `quantity_span` table as the rules.

Cons and risks. Extraction cannot invent a turn the retriever missed, so this loses unless widening (§4.4) ran first. A partial scan cached as a complete sum is worse than no row: later questions trust it. The coverage stamp in the retrieval spec is the mitigation. A hosted model inside this arm blows the 300 ms budget; the arm is not the default prefetch. Graphiti's resolve step shows that "one call" easily becomes several if dedupe and invalidation are also sent to a model. This proposal is one pass, rules first, model only on the abstained residue.

How to test. On the existing `*_eval` LongMemEval database, answer-only, the §3.4 arm of the retrieval spec: model calls on the first pass ≤ the number of aggregate questions, and zero on a second pass over the same spans. Accuracy on count/sum beside retrieval completeness. No write to `:5450` or `:5452`.

### 4.2 Deterministic write-time quantities

Regex and a Duckling-style parser for counts, money, durations, and explicit dates, stored as typed spans. No LLM.

Pros. This is the only idea that is cheaper than Mem0's `infer=False` and more useful, because `infer=False` stores the sentence and still makes the answer model add. Precision can be tested without an API key. It runs in the rules job that already exists.

Cons. Paraphrases ("a couple of times") abstain. That residue is §4.1 or Phase 2, not a reason to turn the general model on for every turn. False positives on pasted logs are the Spec 1 failure; the rules see authored segments only.

How to test. Hand-label a slice of eval-database turns that contain a digit or `$`. Report precision and recall of the rows. Then SQL `SUM` against the questions whose gold evidence is entirely inside the labeled slice. No answer model required for that measurement.

### 4.3 Question-type routing

`count` / `sum` / `date_diff` / `latest` / `lookup` choose the budget and the path. Keywords first. A learned head is Phase 2 and has to beat the keywords.

Pros. Lookup questions do not pay a wide k or an aggregate scan. Aggregate questions do not depend on 12 cosine neighbors containing every event. Cognee's `recall()` already routes "how many" with a rule table; the difference is we then run SQL instead of an LLM-written query.

Cons. A misrouted count becomes a lookup and fails the way the current system fails. The official LongMemEval types are not `count` and `sum`. The router must be scored against a label derived from the question text, and the benchmark type is a feature, not the label.

How to test. Freeze the keyword rules. On the eval export, report agreement with a hand label of question route, then accuracy by route for routed vs always-vector. One factor in the widening harness.

### 4.4 Adaptive depth

Raise k until the similarity gap falls or new sessions stop appearing in the last batch of hits. Stop at the token cap. Tiered pointers (Spec 8) hold the tail.

Pros. Fixed k=12 is the incompleteness the partial slice pointed at. Graphiti's search limits are also fixed, so this is a real difference, and it costs no model.

Cons. "New sessions stopped appearing" is not gold-session coverage. The stopping rule can still miss a low-similarity session that holds the third event, or it can drag in unrelated sessions (the graph-layer "unrelated context" gate). It must not become an unbounded loop.

How to test. Answer-only. Sweep the stop rule. Report gold-session coverage, tokens, accuracy by type, and prefetch p95. The arm that exceeds 300 ms at 10k turns can be reported and cannot become the default.

### 4.5 Additional ideas

**SQL is the aggregator.** When the typed rows exist, inject `<aggregate value="..." spans="..."/>` and do not ask the model to add. The partial slice found only 3 (tiered off) and 1 (tiered on) misses where every evidence turn was present, so this fixes a small set. It is still worth it because it is free and it is the right consumer of §4.2. Test on the subset where retrieval completeness is already 1.

**Same-session typed packing.** ±1 neighbor is the wrong window for a count spread across a session. Once any turn in a session hits, attach that session's quantity rows (summaries and numbers, not the raw turns). Test as the neighbor arm of the widening spec.

**Do not abstain to game the judge.** LongMemEval's official judge marks a wrong answer wrong. An abstention is not a free accuracy point. Report abstention separately if a product mode wants it. Do not optimize the benchmark by refusing.

**Phase 2 small models** (separate note) are how §4.1's residue gets a model that fits a 4 GB T1000, after Cognee's GLiNER path and A-MEM's MiniLM have shown the shape. They are not a reason to skip §4.2.

## 5. Open questions

1. Mem0's paper and SHA `cae3d8cd` disagree about per-fact update calls. Which behavior should a future re-read treat as Mem0, the paper or `main`?
2. Should a later pass pin Graphiti's `resolve_extracted_nodes` prompt count on a single fixture episode, so the "at least two calls" cell becomes a measured integer? It was not run here (no API key, no graph database).
3. Supermemory's extractor was not in the open tree. Leave the row unknown, or is there a second public repository the owner wants cloned?
4. None of these SHAs were executed. Line numbers will move. Re-pin before an implementation copies a behavior.

## Changelog

| Version | Created | Modified | Author | Notes |
|---|---|---|---|---|
| 0.1 | 2026-12-03 | 2026-12-03 | Cursor cloud agent | Source-grounded at pinned SHAs. Compute-aware comparison. No competitor code committed. No copyleft top-level license found. |
