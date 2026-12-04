"""Resource sampler, CPU-only switch, and committed LongMemEval artifacts.

Full-text traces stay in the gitignored artifact tree. The committed set
stores turn ids, hashes, and summaries. A shadow row is a summary and a
hash, never the raw turn.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import threading
from pathlib import Path

from scripts.eval_answer_only import (
    MACHINE_CPU_ONLY,
    NOT_MEASURED,
    machine_label,
    write_harness_json,
)

COMMITTED_KINDS = frozenset({
    "judgments",
    "per_question_metrics",
    "retrieval_traces",
    "ingest_checkpoint",
    "resource_log",
    "ingest_profile",
})
_CHECKPOINT_META = ("order", "owner", "n_turns", "fed", "seconds", "owner_landed_count",
                    "extraction_parked_jobs")
_CHECKPOINT_RUN_KEYS = ("synchronous_commit", "shards", "shard", "failed")
_EMBED_CACHE_KEYS = ("cache_sha256", "cache_count", "device", "precision", "hits", "misses",
                     "live_failed", "live_calls", "live_by_kind", "memo", "live_embed_device",
                     "live_providers", "coverage")
_PROC_STATUS = Path("/proc/self/status")
_HASH = re.compile(r"^[0-9a-f]{64}$")


def read_proc_peak_rss():
    """Peak RSS from VmHWM, in bytes. Missing proc is not measured yet."""
    try:
        text = _PROC_STATUS.read_text()
    except OSError:
        return NOT_MEASURED
    for line in text.splitlines():
        if line.startswith("VmHWM:"):
            return int(line.split()[1]) * 1024
    return NOT_MEASURED


def read_peak_rss():
    """psutil current RSS when it imports, else /proc VmHWM, else unmeasured."""
    proc_peak = read_proc_peak_rss()
    if isinstance(proc_peak, int):
        return proc_peak
    try:
        import psutil
    except ImportError:
        return NOT_MEASURED
    try:
        return int(psutil.Process().memory_info().rss)
    except Exception:
        return NOT_MEASURED


def read_nvidia_vram():
    """Peak-sample input: current GPU memory in MiB, or not measured yet."""
    try:
        proc = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        return NOT_MEASURED
    if proc.returncode != 0 or not proc.stdout.strip():
        return NOT_MEASURED
    values = []
    for line in proc.stdout.splitlines():
        text = line.strip()
        if not text or text.lower() == "[n/a]":
            continue
        try:
            values.append(int(text))
        except ValueError:
            return NOT_MEASURED
    if not values:
        return NOT_MEASURED
    return max(values)


class ResourceSampler:
    def __init__(self, rss_reader=None, vram_reader=None):
        self._rss = rss_reader or read_peak_rss
        self._vram = vram_reader or read_nvidia_vram
        self.peak_ram = None
        self.peak_vram = None

    def sample(self) -> None:
        rss = self._rss()
        if isinstance(rss, int):
            self.peak_ram = rss if self.peak_ram is None else max(self.peak_ram, rss)
        vram = self._vram()
        if isinstance(vram, int):
            self.peak_vram = vram if self.peak_vram is None else max(self.peak_vram, vram)

    def report(self) -> dict:
        return {
            "peak_ram": self.peak_ram if self.peak_ram is not None else NOT_MEASURED,
            "peak_vram": self.peak_vram if self.peak_vram is not None else NOT_MEASURED,
        }

    def __enter__(self):
        self.sample()
        return self

    def __exit__(self, exc_type, exc, tb):
        self.sample()
        return False


def completion_namespace(condition: str, *, cpu_only: bool) -> str:
    """Trace and artifact name for one answer arm.

    The CPU-only arm keeps the ingest checkpoint and does not reuse the GPU
    arm's completed question ids.
    """
    if cpu_only:
        return f"{condition}__cpu"
    return condition


def apply_cpu_only(env: dict) -> dict:
    """Hide CUDA on the T1000 host. The value is empty, not unset."""
    out = dict(env)
    out["CUDA_VISIBLE_DEVICES"] = ""
    out["LME_MACHINE"] = MACHINE_CPU_ONLY
    return out


def wrap_phase(name, work, *, sampler, machine, cpu_only, log_path, env=None, sample_interval_s=0.25):
    if cpu_only:
        source = env if env is not None else os.environ
        updated = apply_cpu_only(dict(source))
        source["CUDA_VISIBLE_DEVICES"] = updated["CUDA_VISIBLE_DEVICES"]
        source["LME_MACHINE"] = updated["LME_MACHINE"]
        machine = MACHINE_CPU_ONLY
    stop = threading.Event()

    def _sample_while_running() -> None:
        while not stop.is_set():
            sampler.sample()
            stop.wait(sample_interval_s)

    worker = threading.Thread(target=_sample_while_running, daemon=True)
    worker.start()
    try:
        result = work()
    finally:
        stop.set()
        worker.join(timeout=max(1.0, sample_interval_s * 4))
        sampler.sample()
    report = sampler.report()
    report["phase"] = name
    report["machine"] = machine_label(machine)
    report["cpu_only"] = bool(cpu_only)
    if log_path is not None:
        dest = Path(log_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(json.dumps(report, indent=2) + "\n")
    return result, report


def publish_retrieval_trace(row: dict) -> dict:
    raw = RAW_TRACE_KEYS.intersection(row)
    if raw:
        raise ValueError(f"refusing raw turn text in retrieval trace: {sorted(raw)}")
    for key in ("question_id", "turn_ids", "turn_hashes", "summaries"):
        if key not in row:
            raise ValueError(f"retrieval trace missing {key}")
    if not (len(row["turn_ids"]) == len(row["turn_hashes"]) == len(row["summaries"])):
        raise ValueError("retrieval trace fields must align")
    return {
        "question_id": row["question_id"],
        "turn_ids": list(row["turn_ids"]),
        "turn_hashes": list(row["turn_hashes"]),
        "summaries": list(row["summaries"]),
    }


RAW_TRACE_KEYS = {
    "content",
    "body",
    "turn_text",
    "haystack",
    "haystack_text",
    "injected_text",
    "raw",
    "raw_text",
    "user_content",
    "assistant_content",
}


def _merge_rows(previous: list, new: list, key: str) -> list:
    order: list = []
    by_id = {}
    for row in list(previous) + list(new):
        row_id = row.get(key)
        if row_id not in by_id:
            order.append(row_id)
        by_id[row_id] = row
    return [by_id[row_id] for row_id in order]


def write_committed(root, kind: str, payload: dict, *, namespace: str | None = None, merge_key: str | None = None) -> Path:
    if kind not in COMMITTED_KINDS:
        raise ValueError(f"refusing kind {kind}")
    filename = f"{kind}.json" if not namespace else f"{kind}_{namespace}.json"
    dest = Path(root) / "committed" / filename
    if merge_key and dest.is_file():
        previous = json.loads(dest.read_text())
        merged = dict(payload)
        for field in ("traces", "questions", "judgments"):
            if field in payload and isinstance(previous.get(field), list):
                merged[field] = _merge_rows(previous[field], payload[field], merge_key)
        payload = merged
    write_harness_json(payload, dest)
    return dest


def _raw_keys(obj, found: list) -> None:
    if isinstance(obj, dict):
        for key, value in obj.items():
            if key in RAW_TRACE_KEYS:
                found.append(key)
            _raw_keys(value, found)
    elif isinstance(obj, list):
        for item in obj:
            _raw_keys(item, found)


def publish_checkpoint(ckpt: dict) -> dict:
    found: list = []
    _raw_keys(ckpt, found)
    if found:
        raise ValueError("refusing raw turn text in checkpoint")
    done = {}
    for qid, meta in (ckpt.get("done") or {}).items():
        done[qid] = {key: meta[key] for key in _CHECKPOINT_META if key in meta}
    out = {"done": done, "owner_map": dict(ckpt.get("owner_map") or {})}
    for key in _CHECKPOINT_RUN_KEYS:
        if key in ckpt:
            out[key] = ckpt[key]
    cache = ckpt.get("embed_cache")
    if isinstance(cache, dict):
        out["embed_cache"] = {k: cache[k] for k in _EMBED_CACHE_KEYS if k in cache}
    return out


def shadow_row(*, summary: str, content_hash: str, turn_id: int) -> dict:
    """A shadow table row. Summary and hash only; there is no content column."""
    if not isinstance(summary, str) or not summary.strip() or len(summary) > 280:
        raise ValueError("summary must be 1..280 characters")
    if not _HASH.fullmatch(content_hash):
        raise ValueError("content hash must be sha256 hex")
    return {"turn_id": turn_id, "summary": summary, "content_hash": content_hash}
