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
requires `--embed-cache` and CPU live embeds: the script sets
`CUDA_VISIBLE_DEVICES` to empty before it loads any model, builds the
live embedder with the CPU execution provider only, and refuses
`--live-embed-device auto`. No shard initialises CUDA, so K processes do
not compete for the 4 GB card. The extraction worker's claim embeds use the
same embedder object, so they run on the CPU too. How fast CPU live embeds
are at full scale is **not measured yet**: arm C's profile has the numbers.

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
