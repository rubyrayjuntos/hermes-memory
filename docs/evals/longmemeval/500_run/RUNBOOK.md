# LongMemEval-S 500 re-run on v1.0.2

Ray runs these commands on his machine. This file does not run them.
The ingest is about 20 hours. Do not point any command at `hermes_memory`,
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

## 4. Ingest on the Quadro T1000 (~20 h)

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

After ingest, dump the eval database again:

```bash
docker exec hermes-eval-lme500-v102 pg_dump -U hermes -Fc hermes_memory_eval_lme500_v102 \
  > "$HOME/hermes-memory-backups/hermes_memory_eval_lme500_v102-after-ingest.dump"
```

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
checkpoint is not treated as already done. It is another long ingest.
Skip it unless that throughput number is the one being collected:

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
