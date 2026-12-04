#!/bin/bash
# Periodically catches tiered_off/tiered_on generation + judging up to
# whatever the ingest process has landed so far, until ingest's checkpoint
# shows all 500 done. Each inner call is itself resumable (skips
# already-done question_ids), so a crash/restart of THIS loop loses
# nothing either.
set -u
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
RUN_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$SCRIPT_DIR"

export LME_ARTIFACT_DIR="${LME_ARTIFACT_DIR:-$RUN_DIR/artifacts}"
CHECKPOINT="${LME_INGEST_CHECKPOINT:-$LME_ARTIFACT_DIR/lme_full_ingest_checkpoint.json}"

if [[ -z "${OPENROUTER_API_KEY:-}" ]]; then
    echo "OPENROUTER_API_KEY must be set in the environment" >&2
    exit 1
fi
if [[ -z "${HYBRID_AGE_DSN:-}${HYBRID_AGE_DSN_LINKIBINKI:-}" ]]; then
    echo "HYBRID_AGE_DSN (or HYBRID_AGE_DSN_LINKIBINKI) must be set" >&2
    exit 1
fi

while true; do
    DONE_COUNT=$(python3 -c "import json, pathlib; p=pathlib.Path(r'''$CHECKPOINT'''); print(len(json.loads(p.read_text())['done']) if p.exists() else 0)" 2>/dev/null || echo 0)
    echo "=== $(date -Iseconds) catch-up pass, ingest has $DONE_COUNT/500 done ==="

    python3 lme_generate_tiered.py --condition tiered_off
    python3 lme_generate_tiered.py --condition tiered_on
    python3 lme_judge.py --condition tiered_off
    python3 lme_judge.py --condition tiered_on

    if [ "$DONE_COUNT" -ge 500 ]; then
        echo "=== ingest complete, running one final catch-up and exiting ==="
        python3 lme_generate_tiered.py --condition tiered_off
        python3 lme_generate_tiered.py --condition tiered_on
        python3 lme_judge.py --condition tiered_off
        python3 lme_judge.py --condition tiered_on
        break
    fi
    sleep 900
done
echo "CATCHUP_LOOP_DONE"
