#!/usr/bin/env python3
"""Fresh-database migration rehearsals for CI.

``from-zero`` applies this tree's ``sql/migrations`` to an empty database.
``upgrade-rollback`` applies tag ``v1.0.1`` (or ``--previous-tag``), dumps
with the server's ``pg_dump``, applies this tree, restores the dump, then
applies this tree again.

Databases must be named ``hermes_ci_*`` on a loopback port that
``scripts/release_gate.py`` does not refuse. The password is never printed.
There are no down migrations; rollback is the dump restore.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import io
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote, urlsplit, urlunsplit

ROOT = Path(__file__).resolve().parents[1]
CI_DATABASE_RE = re.compile(r"^hermes_ci_[a-z][a-z0-9_]{0,48}$")
USER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")
CONTAINER_RE = re.compile(r"^hermes_pg_[a-z0-9_]{1,40}$")
TAG_RE = re.compile(r"^v\d+\.\d+\.\d+$")
MIGRATION_RE = re.compile(r"^(V\d+__.*)\.sql$")
DUMP_PATH = "/tmp/hm-schema-pre.dump"
LOOPBACK = {"127.0.0.1", "localhost", "::1"}

_OPERATOR_PORTS: set[int] | None = None


def operator_ports() -> set[int]:
    """Ports ``release_gate.py`` already refuses. Not restated here."""
    global _OPERATOR_PORTS
    if _OPERATOR_PORTS is None:
        path = Path(__file__).resolve().parent / "release_gate.py"
        spec = importlib.util.spec_from_file_location("hermes_release_gate_ports", path)
        if spec is None or spec.loader is None:
            raise RuntimeError("release_gate.py is missing")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _OPERATOR_PORTS = set(module.OPERATOR_PORTS)
    return _OPERATOR_PORTS


@dataclass(frozen=True)
class Target:
    dsn: str
    user: str
    password: str
    host: str
    port: int
    database: str

    @property
    def label(self) -> str:
        return f"{self.host}:{self.port}/{self.database}"


def parse_target(dsn: str) -> Target:
    """Accept only an explicit loopback CI database. One error string, no echo."""
    message = "DSN is not an isolated loopback hermes_ci rehearsal database"
    if any(c.isspace() for c in dsn):
        raise ValueError(message)
    try:
        parts = urlsplit(dsn)
        database = unquote(parts.path.removeprefix("/"))
        user = unquote(parts.username) if parts.username else ""
        password = unquote(parts.password) if parts.password else ""
        valid = (
            parts.scheme in {"postgres", "postgresql"}
            and parts.hostname in LOOPBACK
            and parts.port is not None
            and parts.port not in operator_ports()
            and not parts.query
            and not parts.fragment
            and CI_DATABASE_RE.fullmatch(database) is not None
            and USER_RE.fullmatch(user) is not None
        )
    except (ValueError, TypeError):
        raise ValueError(message) from None
    if not valid:
        raise ValueError(message)
    return Target(
        dsn=dsn,
        user=user,
        password=password,
        host=str(parts.hostname),
        port=int(parts.port),
        database=database,
    )


def maintenance_dsn(target: Target) -> str:
    parts = urlsplit(target.dsn)
    return urlunsplit((parts.scheme, parts.netloc, "/postgres", "", ""))


def redact(text: str, target: Target) -> str:
    if target.password:
        text = text.replace(target.password, "***")
    return text.replace(target.dsn, target.label)


def version_key(version: str) -> int:
    return int(version[1:])


def migration_checksums(directory: Path) -> dict[str, str]:
    """Same sha256 migrate.py stores in ``migration_history.checksum``."""
    found: dict[str, str] = {}
    for path in sorted(directory.glob("V*.sql")):
        if not MIGRATION_RE.match(path.name):
            continue
        version = path.stem.split("__")[0]
        if version in found:
            raise RuntimeError(f"duplicate migration version {version}")
        found[version] = hashlib.sha256(path.read_bytes()).hexdigest()
    if not found:
        raise RuntimeError(f"no migrations in {directory}")
    return found


@dataclass(frozen=True)
class Preflight:
    added: list[str]
    dropped: list[str]
    changed: list[str]

    @property
    def ok(self) -> bool:
        return not self.dropped and not self.changed


def preflight(previous: dict[str, str], current: dict[str, str]) -> Preflight:
    shared = set(previous) & set(current)
    return Preflight(
        added=sorted(set(current) - set(previous), key=version_key),
        dropped=sorted(set(previous) - set(current), key=version_key),
        changed=sorted((v for v in shared if previous[v] != current[v]), key=version_key),
    )


def export_tag(repo: Path, tag: str, dest: Path) -> None:
    if not TAG_RE.fullmatch(tag):
        raise ValueError("previous tag must look like v1.0.1")
    verify = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "--verify", "--end-of-options", f"refs/tags/{tag}^{{commit}}"],
        capture_output=True,
        text=True,
        check=False,
    )
    if verify.returncode != 0:
        raise RuntimeError(f"tag {tag} is not in this clone")
    archived = subprocess.run(
        ["git", "-C", str(repo), "archive", "--format=tar", "--", tag],
        capture_output=True,
        check=False,
    )
    if archived.returncode != 0:
        raise RuntimeError(f"git archive {tag} failed")
    dest.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(archived.stdout), mode="r:") as bundle:
        bundle.extractall(dest, filter="data")


def load_guard(tree: Path):
    path = tree / "src" / "hermes_memory" / "schema_guard.py"
    if not path.is_file():
        raise RuntimeError("schema_guard.py is missing from the tree under rehearsal")
    name = "schema_guard_" + hashlib.sha256(str(path).encode()).hexdigest()[:12]
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError("schema_guard.py could not be loaded")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def require_container(name: str) -> str:
    if not CONTAINER_RE.fullmatch(name):
        raise ValueError("container name is not a hermes_pg_* rehearsal container")
    return name


def _psycopg():
    import psycopg
    from psycopg import sql
    return psycopg, sql


def recreate_database(target: Target) -> None:
    psycopg, sql = _psycopg()
    with psycopg.connect(maintenance_dsn(target), autocommit=True) as conn:
        conn.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s AND pid <> pg_backend_pid()",
            (target.database,),
        )
        conn.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(target.database)))
        conn.execute(
            sql.SQL("CREATE DATABASE {} OWNER {}").format(sql.Identifier(target.database), sql.Identifier(target.user))
        )
    print(f"recreated {target.database}")


def drop_database(target: Target) -> None:
    psycopg, sql = _psycopg()
    with psycopg.connect(maintenance_dsn(target), autocommit=True) as conn:
        conn.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s AND pid <> pg_backend_pid()",
            (target.database,),
        )
        conn.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(target.database)))
    print(f"dropped {target.database}")


def fetch_versions(target: Target) -> dict[str, str | None]:
    psycopg, _sql = _psycopg()
    with psycopg.connect(target.dsn, autocommit=True) as conn:
        rows = conn.execute("SELECT version, checksum FROM migration_history").fetchall()
    return {str(version): checksum for version, checksum in rows}


def assert_schema_objects(target: Target) -> None:
    psycopg, _sql = _psycopg()
    with psycopg.connect(target.dsn, autocommit=True) as conn:
        conn.execute("LOAD 'age'")
        extensions = {
            row[0]
            for row in conn.execute("SELECT extname FROM pg_extension WHERE extname IN ('age', 'vector')").fetchall()
        }
        if extensions != {"age", "vector"}:
            raise RuntimeError(f"extensions present: {sorted(extensions)}")
        graph = conn.execute(
            "SELECT count(*) FROM ag_catalog.ag_graph WHERE name = %s",
            ("hermes_knowledge",),
        ).fetchone()[0]
        if int(graph) != 1:
            raise RuntimeError(f"hermes_knowledge graph count={graph}")
        if conn.execute("SELECT to_regclass('public.memory_entries')").fetchone()[0] is None:
            raise RuntimeError("memory_entries is missing")
        columns = conn.execute(
            """
            SELECT count(*) FROM information_schema.columns
             WHERE table_schema = 'public' AND table_name = 'conversations'
               AND column_name IN ('embed_model', 'embed_dim')
            """
        ).fetchone()[0]
        if int(columns) != 2:
            raise RuntimeError(f"embed version columns={columns}")
    print(f"PASS objects {target.database}: age, vector, hermes_knowledge, memory_entries, embed columns")


# V25: indexes the per-turn write path needs (graph edge MERGE endpoints and
# existence check, job_claim fail-out, conversation lookups).
HOT_PATH_INDEXES: dict[tuple[str, str], frozenset[str]] = {
    ("hermes_knowledge", "Turn"): frozenset({"idx_turn_vid", "idx_turn_props"}),
    ("hermes_knowledge", "Session"): frozenset({"idx_session_vid", "idx_session_props"}),
    ("hermes_knowledge", "Concept"): frozenset({"idx_concept_vid"}),
    ("hermes_knowledge", "NEXT"): frozenset({"idx_next_start", "idx_next_end", "idx_next_id"}),
    ("hermes_knowledge", "IN_SESSION"): frozenset(
        {"idx_in_session_start", "idx_in_session_end", "idx_in_session_id"}),
    ("hermes_knowledge", "ABOUT"): frozenset({"idx_about_start", "idx_about_end", "idx_about_id"}),
    ("public", "durable_job"): frozenset({"idx_durable_job_live_attempts"}),
    ("public", "conversations"): frozenset({"idx_conversations_owner_session_ts"}),
    # V26 (Sprint 4): quantity_span idempotency key and the aggregate lookups.
    ("public", "quantity_span"): frozenset(
        {"uq_quantity_span_event", "idx_quantity_span_item", "idx_quantity_span_event_date"}),
}


def missing_hot_path_indexes(rows) -> list[str]:
    """rows: (schemaname, tablename, indexname). Returns 'schema.table.index' not found."""
    have: dict[tuple[str, str], set[str]] = {}
    for schema, table, index in rows:
        have.setdefault((str(schema), str(table)), set()).add(str(index))
    return sorted(
        f"{schema}.{table}.{index}"
        for (schema, table), wanted in HOT_PATH_INDEXES.items()
        for index in wanted - have.get((schema, table), set())
    )


def assert_hot_path_indexes(target: Target) -> None:
    psycopg, _sql = _psycopg()
    with psycopg.connect(target.dsn, autocommit=True) as conn:
        rows = conn.execute("SELECT schemaname, tablename, indexname FROM pg_indexes").fetchall()
    missing = missing_hot_path_indexes(rows)
    if missing:
        raise RuntimeError(f"hot-path indexes missing: {missing}")
    count = sum(len(v) for v in HOT_PATH_INDEXES.values())
    print(f"PASS hot-path indexes {target.database}: {count} present")


def run_migrate(script: Path, migrations: Path, target: Target) -> None:
    env = os.environ.copy()
    env["HYBRID_AGE_DSN"] = target.dsn
    env["PGPASSWORD"] = target.password
    proc = subprocess.run(
        [sys.executable, str(script), "--migrations-dir", str(migrations)],
        cwd=str(script.parent.parent),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    sys.stdout.write(redact(proc.stdout, target))
    sys.stderr.write(redact(proc.stderr, target))
    if proc.returncode != 0:
        raise RuntimeError(f"migrate failed rc={proc.returncode}")


def _history_matches(applied: dict[str, str | None], files: dict[str, str]) -> None:
    if set(applied) != set(files):
        missing = sorted(set(files) - set(applied), key=version_key)
        extra = sorted(set(applied) - set(files), key=version_key)
        raise RuntimeError(f"history keys mismatch missing={missing or ['none']} extra={extra or ['none']}")
    bad = sorted((v for v, checksum in applied.items() if checksum != files[v]), key=version_key)
    if bad:
        raise RuntimeError(f"history checksum mismatch {bad}")


def docker_exec(container: str, *args: str) -> None:
    require_container(container)
    proc = subprocess.run(["docker", "exec", container, *args], capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip().replace("\n", " ")[:400]
        raise RuntimeError(f"docker exec failed rc={proc.returncode}: {detail}")


def dump_database(container: str, target: Target) -> None:
    docker_exec(container, "pg_dump", "-U", target.user, "-d", target.database, "-Fc", "-f", DUMP_PATH)
    print(f"dumped {target.database}")


def restore_database(container: str, target: Target) -> None:
    docker_exec(
        container, "pg_restore", "-U", target.user, "-d", target.database,
        "--no-owner", "--exit-on-error", DUMP_PATH,
    )
    print(f"restored {target.database}")


def remove_dump(container: str) -> None:
    try:
        require_container(container)
    except ValueError:
        return
    subprocess.run(["docker", "exec", container, "rm", "-f", DUMP_PATH], capture_output=True, check=False)


def from_zero(target: Target, repo: Path) -> None:
    started = time.perf_counter()
    print(f"from-zero target {target.label}")
    migrations = repo / "sql" / "migrations"
    script = repo / "scripts" / "migrate.py"
    files = migration_checksums(migrations)
    recreate_database(target)
    run_migrate(script, migrations, target)
    applied = fetch_versions(target)
    _history_matches(applied, files)
    guard = load_guard(repo)
    missing = list(guard.missing_versions(applied, guard.list_expected_versions(migrations)))
    if missing:
        raise RuntimeError(f"from-zero head check missing {missing}")
    assert_schema_objects(target)
    assert_hot_path_indexes(target)
    run_migrate(script, migrations, target)
    again = fetch_versions(target)
    if again != applied:
        raise RuntimeError("second migrate changed history")
    elapsed = time.perf_counter() - started
    print(f"PASS from-zero history={len(again)} second_apply_added=0 schema_from_zero_seconds={elapsed:.1f}")


def upgrade_rollback(target: Target, repo: Path, tag: str, container: str) -> None:
    started = time.perf_counter()
    require_container(container)
    print(f"upgrade-rollback target {target.label} tag={tag} container={container}")
    export_root = Path(tempfile.mkdtemp(prefix="hm-prev-"))
    try:
        export_tag(repo, tag, export_root)
        previous_dir = export_root / "sql" / "migrations"
        current_dir = repo / "sql" / "migrations"
        previous_files = migration_checksums(previous_dir)
        current_files = migration_checksums(current_dir)
        report = preflight(previous_files, current_files)
        print(
            "preflight"
            f" added={report.added or ['none']}"
            f" dropped={report.dropped or ['none']}"
            f" changed={report.changed or ['none']}"
        )
        if not report.ok:
            raise RuntimeError("upgrade preflight failed")
        recreate_database(target)
        run_migrate(export_root / "scripts" / "migrate.py", previous_dir, target)
        previous_versions = fetch_versions(target)
        _history_matches(previous_versions, previous_files)
        prev_guard = load_guard(export_root)
        if list(prev_guard.missing_versions(previous_versions, prev_guard.list_expected_versions(previous_dir))):
            raise RuntimeError("previous tag head check failed after its migrate")
        assert_schema_objects(target)
        dump_database(container, target)
        run_migrate(repo / "scripts" / "migrate.py", current_dir, target)
        upgraded = fetch_versions(target)
        _history_matches(upgraded, current_files)
        cur_guard = load_guard(repo)
        if list(cur_guard.missing_versions(upgraded, cur_guard.list_expected_versions(current_dir))):
            raise RuntimeError("current head check failed after upgrade")
        if list(prev_guard.missing_versions(upgraded, prev_guard.list_expected_versions(previous_dir))):
            raise RuntimeError("previous head check failed on the upgraded database")
        assert_hot_path_indexes(target)
        newly = sorted(set(upgraded) - set(previous_versions), key=version_key)
        print(
            f"PASS upgrade previous={len(previous_versions)} current={len(upgraded)}"
            f" newly_applied={newly or ['none']}"
        )
        recreate_database(target)
        restore_database(container, target)
        restored = fetch_versions(target)
        if restored != previous_versions:
            raise RuntimeError("restored history does not match the pre-upgrade snapshot")
        if list(prev_guard.missing_versions(restored, prev_guard.list_expected_versions(previous_dir))):
            raise RuntimeError("previous head check failed after rollback")
        current_missing = set(cur_guard.missing_versions(restored, cur_guard.list_expected_versions(current_dir)))
        expected_missing = set(current_files) - set(previous_versions)
        if current_missing != expected_missing:
            raise RuntimeError("rollback head gap does not match versions added since the previous tag")
        print(
            f"PASS rollback restored={len(restored)}"
            f" current_head_missing={sorted(current_missing, key=version_key) or ['none']}"
        )
        assert_schema_objects(target)
        run_migrate(repo / "scripts" / "migrate.py", current_dir, target)
        again = fetch_versions(target)
        if again != upgraded:
            raise RuntimeError("re-upgrade history does not match the first upgrade")
        assert_hot_path_indexes(target)
        elapsed = time.perf_counter() - started
        print(f"PASS re-upgrade history={len(again)} schema_upgrade_rollback_seconds={elapsed:.1f}")
    finally:
        shutil.rmtree(export_root, ignore_errors=True)
        remove_dump(container)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--dsn", required=True)
    common.add_argument("--repo", type=Path, default=ROOT)
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("from-zero", parents=[common])
    upgrade = sub.add_parser("upgrade-rollback", parents=[common])
    upgrade.add_argument("--previous-tag", default="v1.0.1")
    upgrade.add_argument("--container", required=True)
    args = parser.parse_args(argv)
    target: Target | None = None
    try:
        target = parse_target(args.dsn)
        repo = args.repo.resolve()
        if args.cmd == "from-zero":
            from_zero(target, repo)
        else:
            upgrade_rollback(target, repo, args.previous_tag, args.container)
        drop_database(target)
    except ValueError as exc:
        print(f"FAIL schema rehearsal: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        message = redact(str(exc), target) if target is not None else str(exc)
        print(f"FAIL schema rehearsal: {message}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
