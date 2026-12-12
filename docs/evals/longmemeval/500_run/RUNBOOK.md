# LongMemEval-S 500 re-run on v1.0.2

Ray runs these commands on his machine. This file does not run them.
The old one-process ingest was about 20 hours (derived: 241,342 landable
turns × 301.6 ms/turn from README.md). The fast path below (embed cache,
`synchronous_commit = off` on the eval database, parallel shards) is
**not measured yet**: run the 8-question profiling recipe in §P first.
Do not point any command at `hermes_memory`,
`hermes_memory_installed`, port 5450, or port 5452. The previous eval
database `hermes_memory_eval_longmemeval_500` stays where it is. This run
uses a new database, `hermes_memory_eval_lme500_v102`, on a throwaway
postgres published at `127.0.0.1:5453` (the eval port already used for
`hermes_memory_eval` in the 2026-11-17 shadow notes).

Results of this re-run are **not measured yet** until the artifacts exist.
Do not fill a missing cell with a guess. The 8–16 GB machine is
**not measured yet**. `CUDA_VISIBLE_DEVICES` set to empty is the CPU-only
arm on the T1000 host, labelled `CPU-only on T1000 host`.

`HERMES_PG_PASSWORD` is already in the environment. Do not echo it, and do
not edit `~/.hermes` or a profile config.

## 1. Checkout and image

From the hermes-memory checkout that contains this runbook (v1.0.2 plus
the harness):

```bash
docker build -t hermes-memory-postgres:local -f docker/Dockerfile .
```

## 2. Throwaway eval postgres

```bash
docker rm -f hermes-eval-lme500-v102
docker run -d --name hermes-eval-lme500-v102 \
  -e POSTGRES_USER=hermes \
  -e POSTGRES_PASSWORD="$HERMES_PG_PASSWORD" \
  -e POSTGRES_DB=postgres \
  -p 127.0.0.1:5453:5432 \
  hermes-memory-postgres:local
docker exec hermes-eval-lme500-v102 pg_isready -U hermes -d postgres
docker exec hermes-eval-lme500-v102 \
  psql -U hermes -d postgres \
  -c "CREATE DATABASE hermes_memory_eval_lme500_v102 OWNER hermes;"
```

## 3. Migrate, then dump the empty eval database

Run this from the repository root.

```bash
export HYBRID_AGE_DSN="postgres://hermes:${HERMES_PG_PASSWORD}@127.0.0.1:5453/hermes_memory_eval_lme500_v102"
python scripts/migrate.py --dsn "$HYBRID_AGE_DSN"
mkdir -p "$HOME/hermes-memory-backups"
docker exec hermes-eval-lme500-v102 pg_dump -U hermes -Fc hermes_memory_eval_lme500_v102 \
  > "$HOME/hermes-memory-backups/hermes_memory_eval_lme500_v102-empty.dump"
```

The dump is only `hermes_memory_eval_lme500_v102`. Do not dump
`hermes_memory_installed`.

## Embeddings run on the CPU today

The provider's in-process embedder is `fastembed` with its default ONNX
CPU provider (`src/hermes_memory/embed.py`, `TextEmbedding(model_name=...)`).
The wheel does not install a GPU build. Unless `HYBRID_AGE_EMBED_URL` points
at a GPU server, the T1000 does no ingest work, so the "Quadro T1000" and
"CPU-only on T1000 host" ingest arms currently measure the same thing.
Label results that way. Peak VRAM during ingest is expected to be empty or
`not measured yet`.

## P. 8-question profiling run (~20 min, estimate)

Do this before the full ingest. It needs the eval container from §2. It
uses throwaway databases on that container and touches nothing else. The
questions are in `profile_8_questions.json` (ids only).

- Arm A: today's write path, one process, the first 2 questions.
- Arm B: the same 2 questions with the embed cache and
  `synchronous_commit = off`; live embeds on the GPU (one process).
- Arm C: arm B settings, 4 shards in parallel, all 8 questions. The cache
  is built first by **one GPU process**, and the shards embed their cache
  misses on the **CPU**, so no shard ever initialises CUDA. Expected result:
  8/8 questions landed.
- Arm C3: the same 8 questions and 4 shards, but live embeds go to **one
  shared GPU embed server** instead of four CPU copies (see "Arm C3" below).

Why arm C is set up that way: noun labels and claim texts are produced
during ingest, so they can never be in the cache. In the first run of
arm C each of the four shards loaded its own CUDA model on the 4 GB card.
CUDA ran out of memory, live embeds returned nothing, claims stayed
without a vector (`claims_missing_vec`), and the fail-closed extraction
gate rejected two questions. The cache is therefore built once on the
GPU, and live misses go to the CPU.

From the repository root (databases and variables for arms A and B):

```bash
export LME_DATASET_PATH="/path/to/LongMemEval/data/longmemeval_s_cleaned.json"
export LME_MACHINE="Ray's Quadro T1000 4 GB"
for arm in a b c2; do
  docker exec hermes-eval-lme500-v102 psql -U hermes -d postgres \
    -c "CREATE DATABASE hermes_memory_eval_lmeprof_${arm} OWNER hermes;"
  python scripts/migrate.py --dsn "postgres://hermes:${HERMES_PG_PASSWORD}@127.0.0.1:5453/hermes_memory_eval_lmeprof_${arm}"
done
docker exec hermes-eval-lme500-v102 psql -U hermes -d postgres \
  -c "ALTER DATABASE hermes_memory_eval_lmeprof_b SET synchronous_commit = off;"
docker exec hermes-eval-lme500-v102 psql -U hermes -d postgres \
  -c "ALTER DATABASE hermes_memory_eval_lmeprof_c2 SET synchronous_commit = off;"
```

Arms A and B (already run once; skip if you only want arm C). Arm B reads
the embed cache, so build it first. This is the same single GPU process as
step C1 below, and C1 only adds what is missing. From the repository root:

```bash
python scripts/lme_embed_cache.py --dataset "$LME_DATASET_PATH" \
  --only docs/evals/longmemeval/500_run/profile_8_questions.json --device cuda
cd docs/evals/longmemeval/500_run
PROF="postgres://hermes:${HERMES_PG_PASSWORD}@127.0.0.1:5453/hermes_memory_eval_lmeprof"

time HYBRID_AGE_DSN="${PROF}_a" LME_ARTIFACT_DIR="$PWD/artifacts/prof-a" \
  python scripts/lme_full_ingest.py --only profile_8_questions.json --limit 2 \
  --profile --profile-arm A

time HYBRID_AGE_DSN="${PROF}_b" LME_ARTIFACT_DIR="$PWD/artifacts/prof-b" \
  python scripts/lme_full_ingest.py --only profile_8_questions.json --limit 2 \
  --embed-cache artifacts/embed_cache --profile --profile-arm B
```

Arm C, clean re-run. It uses a new database (`_c2`) and a new artifact
directory, so the 6/8 result of the first run is not resumed. Step C1 is a
single GPU process. Step C2 sets `--live-embed-device cpu` (this is also the
default whenever `--shards` is above 1; the script refuses any other value).
From the repository root:

```bash
# C1: ONE GPU process builds the cache. Needs fastembed-gpu in this venv.
python scripts/lme_embed_cache.py --dataset "$LME_DATASET_PATH" \
  --only docs/evals/longmemeval/500_run/profile_8_questions.json --device cuda
# Preflight: must print "missing": 0 and exit 0 (it exits 1 and warns otherwise).
python scripts/lme_embed_cache.py --dataset "$LME_DATASET_PATH" \
  --only docs/evals/longmemeval/500_run/profile_8_questions.json --check

# C2: 4 shards, cache-first, CPU live embeds (no shard touches CUDA).
cd docs/evals/longmemeval/500_run
PROF="postgres://hermes:${HERMES_PG_PASSWORD}@127.0.0.1:5453/hermes_memory_eval_lmeprof"
mkdir -p artifacts/prof-c2
time (
  for i in 0 1 2 3; do
    HYBRID_AGE_DSN="${PROF}_c2" LME_ARTIFACT_DIR="$PWD/artifacts/prof-c2" \
      python scripts/lme_full_ingest.py --only profile_8_questions.json \
      --shards 4 --shard-index "$i" --embed-cache artifacts/embed_cache \
      --live-embed-device cpu --profile --profile-arm C2 \
      > "artifacts/prof-c2/shard$i.log" 2>&1 &
  done
  wait
)
grep -h "INGEST COMPLETE" artifacts/prof-c2/shard*.log

python - <<'EOF'
import glob, json
for f in sorted(glob.glob("artifacts/prof-*/committed/ingest_profile_*.json")):
    r = json.load(open(f))
    print(f.split("/")[-1], r["landed_turns"], "turns", r["ms_per_landed_turn"], "ms/turn",
          "sync_commit", r["synchronous_commit"], "live", r.get("live_embed_device"),
          "cuda_visible", repr(r.get("cuda_visible_devices")),
          "failed", r.get("failed_count", 0), "cache", r["embed_cache"])
    for q in r.get("failed_questions", []):
        print("   FAILED", q)
EOF
```

Expect `INGEST COMPLETE: 2/2 selected questions landed.` from each shard
(8/8 in total), `live cpu`, `cuda_visible ''` and no `FAILED` lines. If a
question still fails closed, its row in `failed_questions` says why:
`reason` (`extraction_stuck`, `extraction_timeout`, `drain_timeout`,
`queue_not_idle`, `verification_failed`, `ingest_error`), `drain_wait_s`,
`extraction_wait_s`, `claims_missing_vec`, `live_embed_failed` (live embeds
that returned nothing) and the job counts. Send back the three `time` lines,
the printout, and the `artifacts/prof-*/committed/ingest_profile_*.json`
files (ids, counts and timings only). Arm C's throughput is its 8 questions'
landed turns divided by its `time` wall clock. Each profile also has
per-stage timers; stages overlap with the extraction loop, so they can add up
to more than the wall time. To commit a profile, copy it into
`artifacts/committed/`. The profiling databases can be dropped afterwards
with `DROP DATABASE hermes_memory_eval_lmeprof_a;` (and `_b`, `_c2`) on the
same container.

## Arm C3: one shared GPU embed server (live embeds off the CPU)

Arm C2 landed 8/8 but ran at 333 to 397 ms per turn per shard (Ray's C2
profiles) because every shard embeds its noun labels and claim texts on the
CPU, while the GPU sat idle. Arm C3 keeps the cache build as is and adds
`scripts/lme_embed_server.py`: **one** process holds **one** CUDA model on the
T1000 and listens on 127.0.0.1 only. The four shards send their cache-miss
embeds to it (`--live-embed-device server --embed-server URL`). The server
merges concurrent requests from all shards into padded, deduplicated batches
(`--max-batch-texts`, `--max-batch-chars`, `--max-wait-ms`), so the GPU sees
big batches instead of single texts. Each shard also keeps an in-memory LRU
(`--live-memo-size`, default 20000) so a repeated noun label is never embedded
twice. The shards still never initialise CUDA (`CUDA_VISIBLE_DEVICES` is
empty in each shard), so only the server process uses the GPU.

It never falls back silently. If the server is unreachable or serves another
model or dimension, the shard refuses to start with
`embed_server_unreachable` or `embed_server_mismatch`. If it dies mid-run,
the question fails closed with reason `embed_server_error` and the shard
stops. A CPU fallback exists only with the explicit flag
`--embed-server-fallback cpu` and is counted in the profile; do not use it for
this arm.

Order matters on the 4 GB card: the cache build and the server are each a
CUDA process, so they must not run at the same time. Build and check the
cache, then start the server, then run the shards, then stop the server.

From the repository root (new database `hermes_memory_eval_lmeprof_c3`, new
artifact directory `artifacts/prof-c3`, so earlier results are not resumed):

```bash
export LME_DATASET_PATH="/path/to/LongMemEval/data/longmemeval_s_cleaned.json"
export LME_MACHINE="Ray's Quadro T1000 4 GB"
docker exec hermes-eval-lme500-v102 psql -U hermes -d postgres \
  -c "CREATE DATABASE hermes_memory_eval_lmeprof_c3 OWNER hermes;"
python scripts/migrate.py --dsn "postgres://hermes:${HERMES_PG_PASSWORD}@127.0.0.1:5453/hermes_memory_eval_lmeprof_c3"
docker exec hermes-eval-lme500-v102 psql -U hermes -d postgres \
  -c "ALTER DATABASE hermes_memory_eval_lmeprof_c3 SET synchronous_commit = off;"

# 1. Build the cache in ONE GPU process (adds only what is missing), then check it.
python scripts/lme_embed_cache.py --dataset "$LME_DATASET_PATH" \
  --only docs/evals/longmemeval/500_run/profile_8_questions.json --device cuda
python scripts/lme_embed_cache.py --dataset "$LME_DATASET_PATH" \
  --only docs/evals/longmemeval/500_run/profile_8_questions.json --check
# must print "missing": 0 and exit 0

# 2. Parity: the cache was built on the GPU. Re-embed a seeded sample of 500 of its
#    texts on the CPU and compare. Prints cosine stats only (no text).
mkdir -p docs/evals/longmemeval/500_run/artifacts/prof-c3
python scripts/lme_embed_parity.py --dataset "$LME_DATASET_PATH" \
  --only docs/evals/longmemeval/500_run/profile_8_questions.json \
  --cache docs/evals/longmemeval/500_run/artifacts/embed_cache --sample 500 \
  --out docs/evals/longmemeval/500_run/artifacts/prof-c3/parity_cache_vs_cpu.json

# 3. Start the server (loads one CUDA model; refuses to start if CUDA is not active).
python scripts/lme_embed_server.py --device cuda --port 8791 \
  > docs/evals/longmemeval/500_run/artifacts/prof-c3/embed_server.log 2>&1 &
echo $! > docs/evals/longmemeval/500_run/artifacts/prof-c3/embed_server.pid
until curl -sf http://127.0.0.1:8791/health; do sleep 2; done   # prints model, dim, providers
nvidia-smi --query-gpu=memory.used --format=csv                 # ONE process; note the MiB

# 4. Four shards, cache-first, live embeds through the server.
cd docs/evals/longmemeval/500_run
PROF="postgres://hermes:${HERMES_PG_PASSWORD}@127.0.0.1:5453/hermes_memory_eval_lmeprof"
time (
  for i in 0 1 2 3; do
    HYBRID_AGE_DSN="${PROF}_c3" LME_ARTIFACT_DIR="$PWD/artifacts/prof-c3" \
      python scripts/lme_full_ingest.py --only profile_8_questions.json \
      --shards 4 --shard-index "$i" --embed-cache artifacts/embed_cache \
      --live-embed-device server --embed-server http://127.0.0.1:8791 \
      --profile --profile-arm C3 \
      > "artifacts/prof-c3/shard$i.log" 2>&1 &
  done
  wait
)
grep -h "INGEST COMPLETE" artifacts/prof-c3/shard*.log

# 5. Stop the server (SIGTERM; it prints its final stats to the log), then read them.
kill "$(cat artifacts/prof-c3/embed_server.pid)"; sleep 2
tail -n 40 artifacts/prof-c3/embed_server.log

python - <<'EOF'
import glob, json
for f in sorted(glob.glob("artifacts/prof-c3/committed/ingest_profile_*.json")):
    r = json.load(open(f))
    c = r["embed_server"]["client"]
    print(f.split("/")[-1], r["landed_turns"], "turns", r["ms_per_landed_turn"], "ms/turn",
          "live", r.get("live_embed_device"), "cuda_visible", repr(r.get("cuda_visible_devices")),
          "failed", r.get("failed_count", 0))
    print("   server req", c["requests"], "texts", c["texts"], "errors", c["errors"],
          "latency_ms", c["latency_ms"], "batch", c["batch_texts"])
    print("   live_by_kind", r["embed_cache"]["live_by_kind"], "memo", r["embed_cache"]["memo"])
    for q in r.get("failed_questions", []):
        print("   FAILED", q)
EOF
```

Optional, with the server stopped and the GPU free: a fresh CUDA vs CPU
comparison with no cache involved:
`python scripts/lme_embed_parity.py --dataset "$LME_DATASET_PATH" --only docs/evals/longmemeval/500_run/profile_8_questions.json --cuda --sample 300`.

What to expect: `INGEST COMPLETE: 2/2 selected questions landed.` from each
shard (8/8 in total), `live server`, `cuda_visible ''` in every shard
profile, `server req` above 0 with `errors 0`, and no `FAILED` lines.
`nvidia-smi` should show the server as the only process using the GPU. How
much faster this is than C2 (333 to 397 ms/turn) is **not measured yet**; the
profiles answer it. Parity is expected to be near 1.0 but is **not measured
on the box that wrote this change** (it has no GPU), so the numbers come from
your T1000: send the `cosine` block back. If shards print
`embed_server_unreachable` the server is not up; if a shard stops with
`embed_server_error`, restart the server and re-run that shard index
(it resumes).

Send back: the `time` line, the printout above,
`artifacts/prof-c3/committed/ingest_profile_C3_shard*of4.json`,
`artifacts/prof-c3/parity_cache_vs_cpu.json`, the server's final stats (the
`tail` of `embed_server.log`) and the `nvidia-smi` line. The profile's
`embed_server.client` block has request latency and batch sizes;
`embed_cache.live_by_kind` counts live embeds by kind (turn, noun_label, claim),
and `embed_cache.memo` the LRU hits and misses. Drop the database afterwards
with `DROP DATABASE hermes_memory_eval_lmeprof_c3;`.

## Full C3 run, 2026-12-04 to 2026-12-05 (measured, mixed pre/post V25)

This is the first full 500-question ingest with arm C3 (cache-first, four
shards, one shared GPU embed server) on Ray's Quadro T1000 4 GB. **It is not a
clean measurement of any one schema.** The V25 indexes were built
`CONCURRENTLY` on the eval database while the run was going, at about
question 96 to 100 of each shard's 125. Questions before that ran without
V25, and questions after ran with it. The run's total wall time therefore
says nothing about how long a clean V25 run would take.

The source files sit on Ray's machine, not in the repo, because
`artifacts/full-c3/` is outside the `artifacts/committed/` gitignore
exception. Paths are relative to `docs/evals/longmemeval/500_run/`:

- **P0 to P3:** `artifacts/full-c3/committed/ingest_profile_full-c3_shard{0,1,2,3}of4.json`.
  These hold numbers and question ids only, with no turn text. They are not
  committed; only the summary numbers below are.
- **R0:** `artifacts/full-c3/committed/ingest_resource_log_shard0of4.json`
- **S:** `artifacts/full-c3/embed_server.log`. The server's `final_stats` line.
- **W:** `artifacts/full-c3/nvidia_smi_watch.csv` and `artifacts/full-c3/nvidia_smi_during.txt`
- **T:** `artifacts/full-c3/ingest_started.txt` and `artifacts/full-c3/ingest_finished.txt`
- **C:** `artifacts/full-c3/cache_build.log`, `cache_resume.log`, `cache_resume2.log`,
  `cache_check.log`, `cache_check2.log`, and `artifacts/embed_cache/manifest.json`
- **V:** `/tmp/v25/build.log`, `/tmp/v25/run.log`, `/tmp/v25/explain_before.txt`
  and `/tmp/v25/explain_after.txt`. These are absolute paths on Ray's machine,
  produced with `docs/ops/v25_indexes_concurrently.psql` and
  `docs/ops/v25_explain_hot_path.psql`.
- **Ray:** Ray's report on 2026-12-05. Used for numbers that have no file.

### Cache build

- **Wall time: 3 h 11 m 52 s (Ray).** That includes the OOM and the two
  manual resumes. The log times agree. `cache_build.pid` is from 09:52 CST on
  2026-12-04. The second resume started at 13:03:39 CST and took 34.76 s
  (`TIME_CACHE_RESUME2`, C).
- **Texts:** the cache holds 186,601 texts (`count`, C manifest).
  `cache_check2.log` shows `unique_texts` 186,601, `covered` 186,601 and
  `missing` 0 (C).
- **OOM:** the first build stopped at 176,001 of 182,788 new texts with an
  ONNX Runtime CUDA arena allocation failure. The failed request was 1,112,089,344
  bytes (`cache_build.log`, C). The ~3.7 GB of VRAM in use at that point
  comes from Ray; the log does not record it.
- **Manual recovery:**
  - The first resume embedded the remaining 5,605 texts in 1,251.93 s
    (`TIME_CACHE_RESUME`).
  - Four of those texts failed with a further CUDA allocation error
    (`local embed failed`).
  - The check then showed `missing` 4.
  - The second resume embedded those 4, and the check showed `missing` 0 (C).
  - Recovery is manual today. See the open items below.

### Ingest

Totals:

- **Questions:** 500/500, 125/125 on each shard, exit 0 (Ray).
  `failed_count` is 0 and `failed_questions` is empty in P0 to P3.
- **Wall time:** `TIME_FULL_C3 real=41889.71` s, about 11.6 h (Ray). The
  started and finished stamps agree: 2026-12-04 13:09:12 CST to 2026-12-05
  00:47:22 CST, which is 41,890 s (T).
- **VRAM:** flat at 1107 MiB.
  - All 698 samples in W read 1107 MiB.
  - `peak_vram` is 1107 in R0.
  - The server is the only GPU process (1100 MiB, W).
- **Peak RAM, shard 0:** 2,551,918,592 bytes (`peak_ram`, R0).
- **Embed server:**
  - Final stats: 142,636 requests, 262,445 texts, `failed_texts` 0 (S).
  - Each shard's client saw `errors` 0, `failed_texts` 0 and
    `fallback_embeds` 0 (P0 to P3).
- **Cache coverage:** 100% on every shard, `missing` 0 (P0 to P3).

Per shard (P0 to P3):

| Shard | Landed turns | ms/landed turn | `failed_count` | Question wall (s) | `graph_flower` ms/turn | `turn_write_total` ms/turn |
|---|---:|---:|---:|---:|---:|---:|
| 0 | 60,587 | 690.8 | 0 | 41,850.9 | 634.2 | 686.1 |
| 1 | 59,850 | 697.8 | 0 | 41,762.1 | 640.4 | 692.7 |
| 2 | 60,227 | 693.9 | 0 | 41,793.3 | 636.5 | 689.3 |
| 3 | 60,678 | 690.2 | 0 | 41,882.4 | 632.9 | 685.4 |

Almost all of the per-turn cost is the graph write (`graph_flower`). Embeds
are cheap by comparison: `embed_batch` is about 10 ms/turn on shard 0 (P0).

### Before and after V25 (mid-run)

Per-question ms/turn comes from each profile's `questions` list (P0 to P3),
in run order. Aggregates are seconds over landable turns.

| Shard | q0–98 aggregate ms/turn | Peak ms/turn (question) | q101–124 aggregate ms/turn | q101–124 range |
|---|---:|---:|---:|---:|
| 0 | 819.8 | 1,866.2 (q97) | 161.6 | 144.8–172.1 |
| 1 | 819.9 | 1,891.1 (q98) | 162.6 | 145.8–175.1 |
| 2 | 815.8 | 1,919.5 (q99) | 161.0 | 143.7–174.4 |
| 3 | 829.0 | 1,934.1 (q98) | 161.3 | 147.1–172.4 |

- **Before V25,** ms/turn climbed with the size of the database. On every
  shard it went from 71.6–75.4 at q0, to 259.6–276.0 at q10, 566.2–588.2 at
  q50, and 1,517–1,934 for q90–98 (P0 to P3).
- **After V25,** it fell to about 145–175 and stayed flat to q124 (P0 to P3).
  Questions q99 and q100 straddle the build.
- **Index build** (V):
  - Started 00:12:40 CST and ended 00:13:19 CST on 2026-12-05.
  - `build_wall_s` was 38.69.
  - The invalid-index query returned 0 rows.
- **Index count:** Ray reports 120 V25 indexes in place. `build.log` itself
  shows 59 `CREATE INDEX CONCURRENTLY IF NOT EXISTS` statements. For 36 of
  them the index already existed (`NOTICE ... skipping`) (V).
- **Read-only EXPLAIN ANALYZE timings** for the statements the per-turn edge
  MERGE runs (V):

| Query (as labelled in the psql script) | Before | After |
|---|---:|---:|
| Q1a: NEXT edge endpoints + existence check | 1,491.898 ms | 0.788 ms |
| Q2: IN_SESSION edge endpoints + existence check | 856.798 ms | 0.422 ms |
| Q3: Turn MERGE key lookup | 2.115 ms | 4.424 ms |
| Q4: Session MERGE key lookup | 0.166 ms | 0.232 ms |

### Lesson: 8 questions cannot predict scaling

- **The 8-question profile looked fast.** C3 on the 8-question set ran 97.1
  to 102.7 ms/turn (`artifacts/prof-c3/committed/ingest_profile_C3_shard*of4.json`
  on Ray's machine).
- **The full run did not stay there.** The first 8 questions of the full run
  ran 145.1 to 146.6 ms/turn per shard (P0 to P3). Before V25, the cost then
  grew more than 10× as the graph filled up.
- **Why the small run missed it:** a small database hides sequential scans,
  because a scan of a small table is cheap.
- **What to do instead:** any future speed claim needs either a full run, or
  a run long enough to show that ms/turn is flat against database size.

### Target status (this mixed run)

- **This run did not demonstrate the 2 h target.** Only a clean full rerun
  with V25 in place from the first question can measure it. That rerun is
  now recorded in the next section: it finished in `real=7402.552` s
  (~2 h 3 m) and Ray accepted that as the ingest timing baseline.
- **The ~2.7 h-per-shard figure below was an estimate, not a measurement.**
  The post-V25 window of *this* mixed run ran about 161–163 ms/turn on a
  database that was already about 80% full. At that rate, about 60,000 turns
  per shard would have taken roughly 2.7 h per shard, and the estimate
  assumed a flat rate. The clean rerun replaced it with a measurement.

### Open items

- **Unique text count:** the cache and the ingest-time checks count 186,601
  unique texts (C, P0 to P3). Section 4a says 186,603, which was computed
  earlier from the pinned dataset. This is not reconciled yet.
- **Session MERGE:** Ray reports that the Session MERGE on `{name}` still
  seq-scans. The read-only MATCH form in `explain_after.txt` (Q4) uses
  `idx_session_props` and takes 0.232 ms (V). The scan therefore comes from
  the MERGE statement form itself, and V does not reproduce it. This is not
  measured yet.
- **Edge endpoints in `src`:** a possible follow-up would label the edge
  endpoints, so that AGE plans an index lookup without relying on the V25
  expression index.
- **Cache builder:** it should recover from a CUDA OOM on its own, by
  lowering the batch size and retrying, instead of needing a manual resume.

## Clean V25 full C3 run, 2026-12-05 (ingest baseline)

This is the **ingest timing baseline**. It is a clean full 500-question C3
run on Ray's Quadro T1000 4 GB, with the V25 indexes in place from the first
question, on a fresh eval database `hermes_memory_eval_lme500_v25` (port 5453).
The earlier mixed run is kept above for comparison; it is not the baseline.

The source files sit on Ray's machine, not in the repo, because
`artifacts/full-c3-v25/` is outside the `artifacts/committed/` gitignore
exception. Paths are relative to `docs/evals/longmemeval/500_run/` unless
they are absolute under Ray's home:

- **P0 to P3:** `artifacts/full-c3-v25/committed/ingest_profile_full-c3-v25_shard{0,1,2,3}of4.json`.
  Numbers and question ids only, no turn text. Not committed; only the
  summary numbers below are.
- **R0 to R3:** `artifacts/full-c3-v25/committed/ingest_resource_log_shard{0,1,2,3}of4.json`
- **S:** `artifacts/full-c3-v25/embed_server.log` (the server's `final_stats` line)
- **W:** `artifacts/full-c3-v25/nvidia_smi_watch.csv` and `nvidia_smi_during.txt`
- **T:** `artifacts/full-c3-v25/time_full_c3_v25.txt`, `ingest_started.txt`,
  `ingest_finished.txt`, and `shards_exit.txt`
- **D:** `/home/rswan/hermes-memory-backups/hermes_memory_eval_lme500_v25-empty.dump`
- **DB:** `pg_database_size('hermes_memory_eval_lme500_v25')` on the 5453
  container, read on 2026-12-07 at 11:11 CST.

The previous mixed-run cache was reused (`missing` 0 on every shard). The
cache-build OOM and manual recovery are unchanged; see the mixed-run
section.

### Wall time and questions

- **Questions:** 500/500, 125/125 on each shard. `failed_count` is 0 and
  `failed_questions` is empty in P0 to P3. `shards exit 0` (T).
- **Wall time:** `TIME_FULL_C3_V25 real=7402.552 user=6542.407 sys=2243.781`
  (T, `time_full_c3_v25.txt`), about 2 h 3 m.
- **Stamps:** started 2026-12-06 02:05:38 UTC (2026-12-05 20:05:38 CST),
  finished 2026-12-06 04:09:01 UTC (2026-12-05 22:09:01 CST) (T). That
  interval is 7,403 s, which agrees with the `time` line.
- **Compared with the mixed run:** `TIME_FULL_C3 real=41889.71` s
  (~11.6 h) is about 5.7× this wall time (41889.71 / 7402.552).

### Per shard (P0 to P3)

| Shard | Landed turns | ms/landed turn | Question wall (s) | `graph_flower` ms/turn |
|---|---:|---:|---:|---:|
| 0 | 60,587 | 122.1 | 7,394.915 | 65.59 |
| 1 | 59,850 | 122.4 | 7,327.879 | 65.12 |
| 2 | 60,227 | 122.6 | 7,384.581 | 65.91 |
| 3 | 60,678 | 121.6 | 7,379.344 | 65.49 |

`graph_flower` was 632.9–640.4 ms/turn on the mixed run and is about 65
ms/turn here (same profile field).

Per-question `ms_per_turn` still grows with database size, but much more
slowly than before V25. Means of the eight per-question `ms_per_turn`
values (unweighted, P0 to P3):

| Shard | First 8 questions | Last 8 questions |
|---|---:|---:|
| 0 | 81.5 | 160.5 |
| 1 | 82.5 | 162.4 |
| 2 | 82.9 | 162.1 |
| 3 | 79.5 | 162.1 |

That is 79.5–82.9 ms/turn at the start and 160.5–162.4 ms/turn at the end.
Weighted by landable turns the first-eight range is 79.1–82.7 and the
last-eight range is 160.6–162.4 (same lists).

### Resources

- **VRAM:** 1107 MiB in all 124 samples (W). `peak_vram` is 1107 in R0 to R3.
  `nvidia_smi_during.txt` shows the server as the only GPU process, 1107 MiB
  used of 4096 MiB.
- **Peak RAM (per shard process):** 2,551,136,256 to 2,551,492,608 bytes
  (`peak_ram`, R0 to R3).
- **Embed server:** 142,633 requests, 262,415 texts, `failed_texts` 0 (S).
- **Cache coverage:** 100% on every shard, `missing` 0 (P0 to P3).
- **Database size after ingest:** 8,858 MB (9,288,166,547 bytes) (DB).
- **Empty-database dump** (taken after migrate and
  `synchronous_commit = off`, before ingest): 337,568 bytes, sha256
  `5bc7076f9a2eb0299bf1c820677495c4264920ba588fbb46d14d82a2f3c8c797` (D).
  A full `pg_restore -f /dev/null` read of that file exited 0.

### Target status

- **The ~2 h ingest-timing target is met.** Ray accepted this run
  (~2 h 3 m) as the ingest timing baseline on 2026-12-07. Timing work is
  settled for now.
- **QA and accuracy on this V25 ingest are not measured yet.** Answering,
  judging, and a finished accuracy score have not been run against
  `hermes_memory_eval_lme500_v25`.

### Launch recipe fixes (use these on the next full C3 run)

These come from the two failed launches before this run. They belong in
the recipe, not only in a post-mortem.

- **`HERMES_HOME` must point at an empty directory.** On this host,
  `~/.hermes/config.yaml` sets `dsn_env` to `HYBRID_AGE_DSN_DEFAULT`, which
  resolves to the production DSN (`hermes_memory_installed` on port 5452).
  The first shard launch after the server was up exited in 6.472 s with
  `refusing: port 5452 is out of scope` (the harness refused before any
  connection; production was not touched). Setting
  `HERMES_HOME` to an empty directory (this run used
  `artifacts/full-c3-v25/empty_hermes_home`) keeps `load_config()` from
  reading that file, so `HYBRID_AGE_DSN` (the eval database) is used.
  Do not edit `~/.hermes`.
- **For the embed server only, put the NVIDIA pip/conda CUDA library
  directories on `LD_LIBRARY_PATH`.** The first server start refused CUDA
  because `libcublasLt.so.12` was not found (`artifacts/full-c3-v25/failed_attempt1/embed_server.log`).
  On this host the libraries are under
  `/home/rswan/miniconda3/lib/python3.13/site-packages/nvidia/*/lib`.
  Shard processes must not get a CUDA library path: they keep
  `CUDA_VISIBLE_DEVICES` empty.
- **Launch long jobs with `nohup setsid`.** After a spawn error, check
  whether the process actually started before re-running. An earlier
  `pg_dump` of the mixed-run database was orphaned when its `docker exec`
  client died.

### Open items

- **Edge endpoints in `src` (optional):** a possible follow-up would label
  the edge endpoints, so that AGE plans an index lookup without relying on
  the V25 expression index. Not required for the timing baseline.
- **Unique text count:** the cache and the ingest-time checks still count
  186,601 unique texts (P0 to P3, and the earlier cache manifest). Section
  4a says 186,603, computed earlier from the pinned dataset. This is not
  reconciled yet.
- **Cache-builder OOM auto-recovery:** still manual. See the mixed-run
  cache-build notes.
- **Duplicate Turn check:** still open. Not measured yet.
- **Session MERGE `{name}` seq scan:** still the open item from the mixed
  run (not reproduced by the read-only MATCH-form EXPLAIN). Not measured
  yet on this clean run.

## 4. Ingest on the Quadro T1000 (fast path)

### 4a. Build the embed cache once, on the GPU, in one process (required for sharded runs)

This embeds each unique turn text once (186,603 unique texts out of
241,342 landable turns, computed from the pinned dataset) with the same
model and prefix the provider uses. It stores `sha256 -> float32 vector`
under the gitignored `artifacts/embed_cache/` and keeps no text. The
build resumes if stopped, and if the §P cache is already there it only
adds what is missing. A sharded run needs the cache to be complete: build it
in a **single** process, before any shard starts, so no shard has to embed
turns itself.

```bash
python scripts/lme_embed_cache.py --dataset "$LME_DATASET_PATH" --device cuda
python scripts/lme_embed_cache.py --dataset "$LME_DATASET_PATH" --check
```

`--device cuda` is a labelled option: the same ONNX model in fp32 on the
CUDA execution provider. It needs `fastembed-gpu` (onnxruntime-gpu) in the
venv, and it refuses to run rather than falling back to the CPU. If the
4 GB card runs out of memory, lower `--max-batch-chars` (default 24000).
The manifest records `device: cuda` and `precision: fp32`. Reduced
precision is not offered. How closely CUDA vectors match CPU vectors is
**not measured yet**. A CPU-only build (omit `--device cuda`, 70-80 ms per
text on an 8-vCPU dev box, roughly 4 h, an estimate for this host) gives
vectors identical to what a CPU live embed would produce. `--check` prints
the coverage of the dataset's turn texts and exits 1 with a warning below
100%. The ingest runs the same check for its own questions at start and
warns (`--require-full-cache` aborts instead).

Cache misses are noun labels and claim texts, which exist only after the
turn is processed. They go to the live embedder, are counted, and in a
sharded run always run on the CPU (see 4c). The checkpoint records the cache
sha256, hits, misses, `live_failed` (live embeds that returned nothing),
and the cache coverage.

### 4b. Eval database settings

`synchronous_commit = off` only changes durability on a crash: the
database can lose the last few commits, but nothing becomes inconsistent.
Lost commits can include questions the JSON checkpoint already marked
done. So on every resume the ingest first re-checks each checkpointed
owner in this shard: its `conversations` count must match the recorded
`owner_landed_count`, and its extraction backlog must be clean. Questions
that fail the check are dropped from the checkpoint and ingested again
(the log line starts with `RECONCILE:`). Set it on the eval database
only, never on any other database:

```bash
docker exec hermes-eval-lme500-v102 psql -U hermes -d postgres \
  -c "ALTER DATABASE hermes_memory_eval_lme500_v102 SET synchronous_commit = off;"
```

The setting the run saw is recorded in the checkpoint as
`synchronous_commit`.

### 4c. Run K shards in parallel (CPU live embeds), then merge

Owners are per question, so the shards never write the same rows. Pick K
from arm C of §P (4 is the starting point on this host). Each shard keeps
its own checkpoint and resource log and resumes on its own. A sharded run
requires `--embed-cache` and CPU (or shared-server, see arm C3) live embeds: the script sets
`CUDA_VISIBLE_DEVICES` to empty before it loads any model, builds the
live embedder with the CPU execution provider only, and refuses
`--live-embed-device auto`. No shard initialises CUDA, so K processes do
not compete for the 4 GB card. The extraction worker's claim embeds use the
same embedder object, so they run on the CPU too. How fast CPU live embeds
are at full scale is **not measured yet**: arm C's profile has the numbers.
Arm C3 replaces the four CPU copies with one shared GPU embed server
(`--live-embed-device server --embed-server http://127.0.0.1:8791`); use it
for the full run only after its profile shows it is faster and parity looks
right.

```bash
cd docs/evals/longmemeval/500_run
K=4
for i in $(seq 0 $((K - 1))); do
  python scripts/lme_full_ingest.py --shards "$K" --shard-index "$i" \
    --embed-cache artifacts/embed_cache --live-embed-device cpu --profile --profile-arm full \
    > "artifacts/ingest-shard$i.log" 2>&1 &
done
wait
python scripts/lme_full_ingest.py --merge-shards "$K"
```

`--merge-shards` refuses a question done in two shards or shards that
used different caches. It writes the canonical checkpoint that
`lme_generate*.py` read. If a shard stops early or a question fails
closed, re-run the same command for that shard index.

For a C3 / V25 full run, also do the following (see the clean V25
section for why):

- Export `HYBRID_AGE_DSN` to the eval database on port 5453 only, never
  5450 or 5452. Set `HERMES_HOME` to an empty directory so
  `~/.hermes/config.yaml` cannot redirect `dsn_env` at production. Do not
  edit `~/.hermes`.
- Start the embed server as the only CUDA process, with the NVIDIA
  CUDA library directories on that process's `LD_LIBRARY_PATH`.
- Launch the server, the VRAM watchdog, and the four shards with
  `nohup setsid` (or an equivalent) so they survive the shell ending.
  After a spawn error, check whether the process started before re-running.

### 4d. Extraction drain gate

A question is marked done only after its `conversations` rows have
landed, the provider write queue is idle (every turn has finished its
reception and job-enqueue stages), **and** the extraction drain gate
passes: that owner has no
pending, leased or retryable `extract_rules`/`extract_model` jobs, and
no grounded current claim without `fact_vec`. A job leased on its last
attempt counts as pending until its lease expires. Before this gate, the
hybrid arm could start before `claims.fact_vec` existed, because only
the extraction worker writes it. The gate fails closed: it deletes the
owner's rows and does not mark the question done. It fails after
`LME_EXTRACTION_MAX_WAIT_S` (default 1800 s, reason `extraction_timeout`),
or after 60 s with reason `extraction_stuck` when no job is live and the
missing-vector count has stopped changing (a job whose embed returned
nothing is marked done with its claim unembedded, so waiting longer cannot
help). With `--profile`, the profile JSON lists every failed question in
`failed_questions` with its reason, `drain_wait_s`, `extraction_wait_s`,
`claims_missing_vec`, `live_embed_failed` and job counts; passing questions
carry the same timing fields. The checkpoint's `failed` map keeps the reason
codes. Jobs parked after 5 attempts
are recorded per question as `extraction_parked_jobs`.

### 4e. Dump once

After the merge, dump the eval database once. Every Sprint 3 sweep
restores from this file instead of ingesting again:

```bash
docker exec hermes-eval-lme500-v102 pg_dump -U hermes -Fc hermes_memory_eval_lme500_v102 \
  > "$HOME/hermes-memory-backups/hermes_memory_eval_lme500_v102-after-ingest.dump"
```


Restoring this dump into a fresh database (`DROP DATABASE`, `CREATE DATABASE`, `pg_restore`) leaves 4 errors on 2026-12-12. Run [`docs/ops/restore_eval_dump_fixups.psql`](../../../ops/restore_eval_dump_fixups.psql) afterwards with `-v old_oid=<ag_graph.graphid>` (1809184 for the v25 dump). It remaps the AGE graph id to the new schema oid, rebuilds the vid indexes, and builds the two HNSW indexes without parallel workers. Check: flag-off `lme_quantity_exit.py run --phase off_pre` is 500/500 byte-identical to the Sprint 3 reference.

### 4f. Old one-process path (~20 h, derived)

Still supported. It runs without the cache, shards or settings above:

```bash
export LME_DATASET_PATH="/path/to/LongMemEval/data/longmemeval_s_cleaned.json"
export LME_MACHINE="Ray's Quadro T1000 4 GB"
cd docs/evals/longmemeval/500_run
python scripts/lme_full_ingest.py
```

The script samples peak RSS (psutil or `/proc`) and peak VRAM (`nvidia-smi`
when it is present, otherwise the string `not measured yet`). It refuses a
DSN whose database is not an `_eval` segment or whose port is 5450 or 5452.
The baseline it applies is `retrieval_mode=vector`, `extract_mode=rules_only`,
extract URL and model unset, optional modules off, `min_similarity` 0.58.

## 5. Answer and judge

Back at the repo root, with `HYBRID_AGE_DSN` still the eval database:

```bash
cd docs/evals/longmemeval/500_run
python scripts/lme_generate.py --condition no_memory
python scripts/lme_generate_tiered.py --condition tiered_off
python scripts/lme_generate_tiered.py --condition tiered_on
python scripts/lme_judge.py --condition no_memory
python scripts/lme_judge.py --condition tiered_off
python scripts/lme_judge.py --condition tiered_on
```

`full_context` stays on the fixed 50-question subset:

```bash
python scripts/lme_generate.py --condition full_context
python scripts/lme_judge.py --condition full_context
```

Cost in the committed JSON is the figure the API returned. When the API
does not return one, the field is `not measured yet`. The spend cap still
uses a local estimate so a run can stop; that estimate is not the published
cost.

Committed files land in `artifacts/committed/`. Full-text traces stay in
the gitignored `artifacts/` tree.

### 5b. Sprint 3 fixed retrieval sweeps

Run these only after the `tiered_on` baseline above is generated and judged in the same `LME_ARTIFACT_DIR` (the arms read the same merged ingest checkpoint). Every arm is answer-only against the same eval database and changes one factor from the baseline (`tiered_injection` on, `vector_k` 12, injection cap 1080, `retrieval_mode` vector, `min_similarity` 0.58). The arm table is `scripts/eval_sweep_arms.py` (repo root); the arm list comes from ROADMAP item 3 and the retrieval-widening spec §3.3.

| Arm | Factor changed | Notes |
|---|---|---|
| `tiered_off` | `tiered_injection` false | The existing condition: `lme_generate_tiered.py --condition tiered_off`. |
| `vector_k_24`, `vector_k_48` | `vector_k` | |
| `cap_2000`, `cap_4000` | injection cap | Raises `INJECTION_HARD_CAP` inside the harness process only; `src/` is unchanged. `full_span_cap` 4 and `pointer_cap` 15 stay at their defaults, so a larger cap may not fill; the summary records both. |
| `hybrid` | `retrieval_mode` hybrid | Skipped and recorded in `committed/sweep_skip_sweep_hybrid.json` when the database has 0 claims rows. The claims row count is recorded on every row. |
| `combined_k48` | `vector_k` 48, cap 1080, tiered on | Lexical arm is off: the lexical spec has not landed. |

Not in this set: `min_similarity` 0.55 (ROADMAP: a later labelled arm), neighbors none or quantity rows (not a ROADMAP fixed arm), and the query-time extraction arm.

Each arm writes `lme_traces/sweep_<arm>.jsonl`, `lme_judged/sweep_<arm>.jsonl` and its own ledgers (`sweep_<arm>`, `judge_sweep_<arm>`). The answer cap defaults to $15 and the judge cap to $3 per arm. Raise them with `--answer-cap-usd` and `--judge-cap-usd`. When a cap stops a run the next run resumes. Print the arm list and the dry-run based cost estimates without connecting:

```bash
PYTHONPATH=src python3 -m scripts.eval_sweep_arms plan
```

Run one arm (answer, then judge), with the same environment as the baseline run (`HERMES_HOME` empty, `HYBRID_AGE_DSN` the eval database, `OPENROUTER_API_KEY` set, `LME_ARTIFACT_DIR`, `LME_INGEST_CHECKPOINT`):

```bash
cd docs/evals/longmemeval/500_run
python3 scripts/lme_generate_tiered.py --arm vector_k_24
python3 scripts/lme_judge.py --arm vector_k_24
```

Build the report JSON (ids, counts, tokens, latency and labels only; the writer refuses raw turn text):

```bash
cd ../../../..   # repo root
PYTHONPATH=src python3 -m scripts.eval_sweep_arms summarize \
  --artifact-dir "$LME_ARTIFACT_DIR" --out docs/evals/longmemeval/sprint3_sweeps.json \
  --git-sha "$(git rev-parse HEAD)" --answer-model anthropic/claude-sonnet-5 \
  --judge-model openai/gpt-4o-2024-08-06 --machine "Ray's Quadro T1000 4 GB"
```

Per arm the report has: questions run and judged, answer and judge tokens, answer and judge cost (`not measured yet` unless every row carried one), prefetch p50/p95, embed latency (`not measured yet`), gold-session coverage (questions whose gold sessions were all injected), mean session and turn recall, mean spans and sessions injected, and accuracy overall and by question type. Dollar estimates before running are in `plan` and come from `dryrun_20q_final_report.json`; they are estimates.

### 5c. Empty answer replies and the judge model

**Empty replies.** On 2026-12-07 the baseline answer step crashed three times on the same question with `'NoneType' object has no attribute 'strip'`: the answer model returned HTTP 200 with `content: null`. `call_openrouter` now reads the reply safely. It retries an empty reply (`null`, `""`, whitespace, no choices) within the same bounded attempt count (5). If every attempt is empty it returns `content=""` with `empty_reply=True` instead of raising. The generator then writes the trace row with `hypothesis: ""`, `answer_failed: true` and `answer_error: "empty_reply_after_<n>_attempts"`, and the run continues. The judge spends no call on such a row and writes a judged row with `label_correct: false`, `answer_failed: true` and `judge_verdict_raw: "not judged: answer failed"`. The summary counts these in `answer_failed` and scores them wrong, even if they were never judged. Transport and HTTP errors still raise after the retries, as before. If the **judge** returns empty on every attempt, its cost is kept in the ledger but no judged row is written, so the next run judges that question again. The recorded `cost_usd` of a call is the sum of the costs the API reported over its attempts.

**Judge model.** `lme_judge.py --judge-model <id>` or the env var `LME_JUDGE_MODEL` selects the judge. The flag wins over the env var. The default is `openai/gpt-4o-2024-08-06`, the official judge, which stays the headline baseline judge. Each judged row records `judge_model`. With the default judge the judged file keeps its old name, `lme_judged/<namespace>.jsonl`. Any other judge writes `lme_judged/<namespace>__judge-<slug>.jsonl` (for example `sweep_hybrid__judge-gpt-4o-mini.jsonl`), with its own ledger and committed file, so skip-if-done never mixes judges.

Sweeps use the cheaper judge by default: `openai/gpt-4o-mini`. To judge one arm with it:

```bash
python3 scripts/lme_judge.py --arm vector_k_24 --judge-model openai/gpt-4o-mini
```

`summarize` reads the official judge's files for every row unless told otherwise. `--judge-file-model <id>` selects the sweep arms' judged files, and `--baseline-judge-file-model <id>` selects the baseline and `tiered_off` rows. So a sweep judged by gpt-4o-mini can sit in one report beside the gpt-4o baseline. Each arm entry in the report names its `judge_file` and lists the `judge_models` seen in the rows. A sweep judged by gpt-4o-mini is not comparable with the gpt-4o baseline. To compare, re-judge the baseline traces with the same cheap judge into its own file:

```bash
python3 scripts/lme_judge.py --condition tiered_on --judge-model openai/gpt-4o-mini
PYTHONPATH=src python3 -m scripts.eval_sweep_arms summarize --artifact-dir "$LME_ARTIFACT_DIR" \
  --judge-file-model openai/gpt-4o-mini --out docs/evals/longmemeval/sprint3_sweeps_mini_judge.json
```

Every trace row records the configuration it actually ran (`arm_config`, including `full_span_cap` and `pointer_cap`), and the report prints that record. It flags `config_consistent: false` when rows differ and `config_differs_from_arm` when the recorded factors do not match the arm. For a `--cpu-only` sweep, add `--cpu-only` to `summarize` so it reads the `__cpu` traces and judgments.

A winning arm is a recommendation. No default in `src/` changes from this report.

## 6. CPU-only arm on the same host

Same database and the same ingest checkpoint, answer-only, CUDA hidden. This does not re-ingest. The trace file is `artifacts/lme_traces/tiered_on__cpu.jsonl`, so questions already answered on the GPU are answered again here. The GPU `tiered_on` trace and its resource log stay in place.

```bash
export LME_MACHINE="CPU-only on T1000 host"
CUDA_VISIBLE_DEVICES= python scripts/lme_generate_tiered.py --condition tiered_on --cpu-only
CUDA_VISIBLE_DEVICES= python scripts/lme_judge.py --condition tiered_on --cpu-only
```

A separate CPU-only ingest uses its own artifact directory so the T1000
checkpoint is not treated as already done. Embedding already runs on the
CPU (see "Embeddings run on the CPU today"), so today this arm repeats
the T1000 ingest. Skip it unless that throughput number is the one being
collected:

```bash
export LME_ARTIFACT_DIR="$PWD/artifacts-cpu"
CUDA_VISIBLE_DEVICES= python scripts/lme_full_ingest.py --cpu-only
```

## 7. Manual or weekly ~30-question smoke

Not on every pull request. CI runs the fixture smoke, which has no hosted
model. On this machine:

```bash
python scripts/lme_generate_tiered.py --condition tiered_on --limit 30
python scripts/lme_judge.py --condition tiered_on
```

## 8. What to commit after the run

From `artifacts/committed/` only: judgments, per-question metrics, retrieval
traces (turn ids, hashes, summaries), ingest checkpoint metadata, and
resource logs. Leave full-text traces untracked. Record the machine name
on each resource log. Leave the 8–16 GB machine as `not measured yet`.


## Sprint 4: quantity aggregate exit (free) and judged arm (paid)

Eval database only (`hermes_memory_eval_lme500_v25` on 5453, V26 applied). Source an env file that sets `HYBRID_AGE_DSN`, `LME_DATASET_PATH`, `LME_ARTIFACT_DIR`, `LME_INGEST_CHECKPOINT` and `LME_REFERENCE_TRACE` without printing secrets.

```bash
python3 scripts/migrate.py --dsn "$HYBRID_AGE_DSN"                     # applies V26
cd docs/evals/longmemeval/500_run/scripts
python3 lme_quantity_exit.py run --phase off_pre                       # flag off, before backfill
python3 ../../../../scripts/quantity_backfill.py --dsn "$HYBRID_AGE_DSN" --out "$LME_ARTIFACT_DIR/backfill_stats.json"
python3 lme_quantity_exit.py run --phase off_post                      # flag off, after backfill
python3 lme_quantity_exit.py run --phase on                            # flag on
python3 lme_quantity_exit.py summarize --out ../artifacts/committed/2026-12-11-sprint4-quantity-exit.json \
  --judge-file ../artifacts/baseline-v25/lme_judged/tiered_on.jsonl \
  --backfill-json "$LME_ARTIFACT_DIR/backfill_stats.json" --reference-trace "$LME_REFERENCE_TRACE" --git-sha "$(git rev-parse --short HEAD)"
```

No model calls. Judged accuracy with the flag on costs money and needs Ray's go (estimate about $2.61 for 500 questions at the Sprint 3 gpt-4o rates, about $0.34 if only the 65 changed questions are answered):

```bash
# only the questions whose injection the flag changed (ids written from the exit JSON's routed_questions)
python3 scripts/lme_generate_tiered.py --arm quantity_aggregate --qids-file "$LME_ARTIFACT_DIR/changed_qids.txt" --answer-cap-usd 0.45
python3 scripts/lme_judge.py --arm quantity_aggregate --judge-cap-usd 0.10
```


## Sprint 4b: rules v2 exit (free) and the judged arm (paid)

Eval database only. Rules v2 rows replace the v1 rows: delete the eval database's `quantity_span` rows, then backfill. State claims are rewritten idempotently; check that `state_claims_current` is unchanged.

```bash
python3 scripts/quantity_backfill.py --dsn "$HYBRID_AGE_DSN" --out "$LME_ARTIFACT_DIR/backfill_stats_v2.json"
cd docs/evals/longmemeval/500_run/scripts
python3 lme_quantity_exit.py run --phase off_post                                      # flag off, vs the Sprint 3 reference
python3 lme_quantity_exit.py run --phase on --routes date_diff,count,sum,latest        # score every route
python3 lme_quantity_exit.py summarize --out ../artifacts/committed/2026-12-12-sprint4b-quantity-exit.json \
  --judge-file ../artifacts/baseline-v25/lme_judged/tiered_on.jsonl --backfill-json "$LME_ARTIFACT_DIR/backfill_stats_v2.json" \
  --reference-trace "$LME_REFERENCE_TRACE" --previous-json <the Sprint 4 all-routes counts> --git-sha "$(git rev-parse --short HEAD)"
```

Paid, needs Ray's go: only the count/sum questions whose bytes are new under `quantity_aggregate_4b` (`judged_accuracy_flag_on.judged_question_ids`; 6 questions, estimate $0.0313):

```bash
python3 lme_generate_tiered.py --arm quantity_aggregate_4b --qids-file "$LME_ARTIFACT_DIR/judged_qids_4b.txt" --answer-cap-usd 0.05
python3 lme_judge.py --arm quantity_aggregate_4b --judge-cap-usd 0.02
```
