"""Doctor and per-module migrate for a throwaway ``*_eval`` database.

Resource lines come from the manifest. A missing module table is drift.
Turning a module off does not delete conversation rows.
"""

from __future__ import annotations

import argparse
import hashlib
import re
import sys
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from psycopg import sql

from hermes_memory.librarian_install import InstallError, parse_database
from hermes_memory.module_manifest import (
    LoadedManifest,
    ManifestError,
    ModuleDeclaration,
    load_manifest,
    load_manifest_text,
    render_resource_report,
)

FORBIDDEN_PORTS = frozenset({5450, 5452})
PRODUCTION_NAMES = frozenset({"hermes_memory", "hermes_memory_installed"})


def _eval_name(name: str) -> bool:
    return name.endswith("_eval") or "_eval_" in name


def checked_target(dsn: str):
    """Refuse a production port or database before any connection. Never echo the URI."""
    try:
        target = parse_database(dsn=dsn, host=None, port=None, name=None, user=None)
    except InstallError as exc:
        raise ManifestError([str(exc)]) from None
    if target is None:
        raise ManifestError(["a database needs a URI with a loopback host, port, name, and user"])
    if target.name in PRODUCTION_NAMES or not _eval_name(target.name):
        raise ManifestError([
            f"refusing database {target.name}. "
            "The doctor and the module installer run only on a throwaway *_eval database."
        ])
    return target


def open_eval_database(dsn: str):
    """Connect only after the port and database name are allowed."""
    checked_target(dsn)
    import psycopg

    return psycopg.connect(dsn)


def prepare_eval_database(base_dsn: str, name: str, *, drop_only: bool = False) -> None:
    """Create or drop ``name`` on the same server as ``base_dsn``.

    ``name`` has to be a throwaway ``*_eval`` database. Ports 5450 and 5452
    are refused before a socket is opened. The URI is not printed.
    """
    if name in PRODUCTION_NAMES or not _eval_name(name):
        raise ManifestError([
            f"refusing database {name}. Use a throwaway *_eval database."
        ])
    if not name.replace("_", "").isalnum():
        raise ManifestError([f"refusing database {name}."])
    parts = urlsplit(base_dsn)
    if parts.port in FORBIDDEN_PORTS:
        raise ManifestError([f"refusing port {parts.port}"])
    if parts.hostname not in {"127.0.0.1", "localhost", "::1"}:
        raise ManifestError(["refusing a database host that is not loopback"])
    if parts.username is None or parts.port is None:
        raise ManifestError(["a database needs a URI with a loopback host, port, name, and user"])
    maintenance = urlunsplit((parts.scheme, parts.netloc, "/postgres", "", ""))
    import psycopg

    connection = psycopg.connect(maintenance, autocommit=True)
    try:
        connection.execute(
            """
            SELECT pg_terminate_backend(pid)
              FROM pg_stat_activity
             WHERE datname = %s
               AND pid <> pg_backend_pid()
            """,
            (name,),
        )
        connection.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(name)))
        if not drop_only:
            connection.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    finally:
        connection.close()


def _assert_connection_is_eval(connection) -> None:
    row = connection.execute("SELECT current_database(), inet_server_port()").fetchone()
    if row is None:
        raise ManifestError(["refusing a database connection that did not report its name"])
    name, port = str(row[0]), int(row[1])
    if port in FORBIDDEN_PORTS:
        raise ManifestError([f"refusing port {port}"])
    if name in PRODUCTION_NAMES or not _eval_name(name):
        raise ManifestError([
            f"refusing database {name}. "
            "The doctor and the module installer run only on a throwaway *_eval database."
        ])


_MODULE_SQL = re.compile(r"^V[1-9][0-9]*__[A-Za-z0-9_]+\.sql$")


def module_history_version(module: ModuleDeclaration) -> str:
    """Key stored in ``migration_history``. It is not a core ``V`` number."""
    filename = Path(module.lifecycle.migrate).name
    if not _MODULE_SQL.fullmatch(filename):
        raise ManifestError([
            f"{module.source}: lifecycle.migrate file must be named V<number>__<name>.sql "
            "inside the module directory."
        ])
    number = filename.split("__", 1)[0]
    return f"module:{module.name}:{number}"


def migration_path(module: ModuleDeclaration, repo_root: Path) -> Path:
    relative = Path(module.lifecycle.migrate)
    if relative.is_absolute() or ".." in relative.parts or relative.suffix != ".sql":
        raise ManifestError([
            f"{module.source}: lifecycle.migrate must be a relative .sql path inside the repository."
        ])
    path = (repo_root / relative).resolve()
    root = repo_root.resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise ManifestError([
            f"{module.source}: lifecycle.migrate {module.lifecycle.migrate} is not a file "
            "under the repository. Point it at the module's SQL migration."
        ])
    return path


def install_module(manifest_path: Path, connection, *, repo_root: Path) -> None:
    """Apply the module migration when ``enabled`` is true.

    A module that is off is not migrated and the connection is not used.
    This does not delete conversation rows.
    """
    module = load_manifest_text(
        manifest_path.read_text(encoding="utf-8"),
        source=str(manifest_path),
    )
    if not module.enabled:
        raise ManifestError([
            f"{manifest_path}: module '{module.name}' is off. "
            "Set enabled: true, migrate, then set enabled: false to roll back. "
            "Stored conversations stay."
        ])
    _assert_connection_is_eval(connection)
    version = module_history_version(module)
    script = migration_path(module, repo_root).read_text(encoding="utf-8")
    checksum = hashlib.sha256(script.encode("utf-8")).hexdigest()
    _ensure_history(connection)
    existing = connection.execute(
        "SELECT checksum FROM migration_history WHERE version = %s",
        (version,),
    ).fetchone()
    if existing is not None and existing[0] and existing[0] != checksum:
        raise ManifestError([
            f"module '{module.name}' migration {version} is already in migration_history "
            "with a different file. Add a new V file instead of editing the applied one."
        ])
    if existing is None:
        from psycopg import ClientCursor

        with ClientCursor(connection) as cursor:
            cursor.execute(script)
        connection.execute(
            """
            INSERT INTO migration_history (version, filename, checksum, execution_time_ms)
            VALUES (%s, %s, %s, %s)
            ON CONFLICT (version) DO NOTHING
            """,
            (version, module.lifecycle.migrate, checksum, 0),
        )
    connection.commit()


def _ensure_history(connection) -> None:
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS migration_history (
            version TEXT PRIMARY KEY,
            filename TEXT NOT NULL,
            checksum TEXT,
            applied_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            execution_time_ms INTEGER NOT NULL DEFAULT 0
        )
        """
    )


def set_module_enabled(manifest_path: Path, enabled: bool) -> None:
    """Rewrite only the ``enabled`` flag. This does not touch a database."""
    if type(enabled) is not bool:
        raise ManifestError(["enabled must be true or false. New modules set enabled: false."])
    import yaml

    text = manifest_path.read_text(encoding="utf-8")
    loaded = yaml.safe_load(text)
    if not isinstance(loaded, dict):
        raise ManifestError([f"{manifest_path}: manifest must be a mapping of the contract fields."])
    loaded["enabled"] = enabled
    dumped = yaml.safe_dump(loaded, sort_keys=False)
    load_manifest_text(dumped, source=str(manifest_path))
    manifest_path.write_text(dumped, encoding="utf-8")


def conversation_count(connection) -> int:
    row = connection.execute("SELECT count(*)::bigint FROM conversations").fetchone()
    if row is None:
        raise ManifestError(["conversations count returned no row"])
    return int(row[0])


def module_migration_recorded(connection, module: ModuleDeclaration) -> bool:
    history = connection.execute("SELECT to_regclass('public.migration_history')").fetchone()
    if history is None or history[0] is None:
        return False
    row = connection.execute(
        "SELECT 1 FROM migration_history WHERE version = %s",
        (module_history_version(module),),
    ).fetchone()
    return row is not None


def doctor_lines(module: ModuleDeclaration, *, table_present: bool, expect_table: bool) -> str:
    body = render_resource_report(module).rstrip("\n")
    if expect_table and not table_present:
        return f"{body}\ndrift: module {module.name} table {module.table} is missing"
    return body


def doctor_connection(manifest: LoadedManifest, connection) -> str:
    """Quote resources. Drift means an enabled or already-migrated module lost its table.

    A module that is off and has no ``migration_history`` row is not drift when
    its table is absent. Core migrate does not create that table.
    """
    _assert_connection_is_eval(connection)
    parts: list[str] = []
    for module in manifest.modules():
        row = connection.execute(
            "SELECT to_regclass(%s)",
            (f"public.{module.table}",),
        ).fetchone()
        present = row is not None and row[0] is not None
        recorded = module_migration_recorded(connection, module)
        parts.append(doctor_lines(
            module,
            table_present=present,
            expect_table=module.enabled or recorded,
        ))
    return "\n".join(parts) + ("\n" if parts else "")


def main(argv: list[str] | None = None) -> int:
    """``hermes-memory-doctor``. Prints manifest text and drift. Exit 1 on drift, 2 on refusal."""
    parser = argparse.ArgumentParser(
        prog="hermes-memory-doctor",
        description="Report module resources from the manifest, and drift when a module table is missing.",
    )
    parser.add_argument("--dsn", required=True, help="Throwaway *_eval database. Ports 5450 and 5452 are refused.")
    args = parser.parse_args(argv)
    try:
        checked_target(args.dsn)
    except ManifestError as exc:
        print(f"Librarian: {exc}", file=sys.stderr)
        return 2
    try:
        connection = open_eval_database(args.dsn)
    except ManifestError as exc:
        print(f"Librarian: {exc}", file=sys.stderr)
        return 2
    except Exception:
        print("Librarian: database connection failed.", file=sys.stderr)
        return 2
    try:
        manifest = load_manifest()
        report = doctor_connection(manifest, connection)
    except ManifestError as exc:
        print(f"Librarian: {exc}", file=sys.stderr)
        return 2
    finally:
        connection.close()
    print(report, end="")
    if "drift:" in report:
        return 1
    return 0
