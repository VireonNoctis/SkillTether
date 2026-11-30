"""APSW-backed, append-only local run history with transactional schema migrations."""
from __future__ import annotations

import os
import re
import stat
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import apsw
import apsw.bestpractice

from .locale_tags import validate_bcp47_tag
from .redaction import redact_sensitive_text

_SHA256 = re.compile(r"^[a-f0-9]{64}$")
_SAFE_METADATA = re.compile(r"^[^\x00-\x1f\x7f-\x9f]{1,128}$")
APPLICATION_ID = 0x534B544C  # "SKTL"
SCHEMA_VERSION = 1
BUSY_TIMEOUT_MS = 5_000
_EXPECTED_COLUMNS = (
    "id", "created_at", "source_fingerprint", "target_fingerprint",
    "source_locale", "target_locale", "provider", "status",
)


def default_history_path() -> Path:
    return Path.home() / ".skilltether" / "history.sqlite3"


def _validate_metadata(
    *, source_fingerprint: str, target_fingerprint: str,
    source_locale: str, target_locale: str, provider: str, status: str,
) -> None:
    if not _SHA256.fullmatch(source_fingerprint) or not _SHA256.fullmatch(target_fingerprint):
        raise ValueError("History fingerprints must be lowercase SHA-256 digests")
    try:
        validate_bcp47_tag(source_locale)
        validate_bcp47_tag(target_locale)
    except ValueError:
        raise ValueError("History locales must be well-formed BCP 47 language tags") from None
    for label, value in (("provider", provider), ("status", status)):
        if not isinstance(value, str) or not _SAFE_METADATA.fullmatch(value):
            raise ValueError(f"History {label} must be 1–128 printable characters without control characters")
        if redact_sensitive_text(value) != value:
            raise ValueError(f"History {label} resembles credential material and cannot be persisted")


def _prepare_private_database(path: Path) -> None:
    """Create a private database file without following a final-component symlink."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        path.lstat()
    except FileNotFoundError:
        flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0)
        try:
            descriptor = os.open(path, flags, 0o600)
        except FileExistsError:
            pass
        else:
            os.close(descriptor)
    try:
        existing = path.lstat()
    except OSError as exc:
        raise ValueError(f"Unable to inspect local history database ({exc.__class__.__name__})") from None
    if not stat.S_ISREG(existing.st_mode):
        raise ValueError("History database path must be a regular file, not a symlink or special filesystem entry")
    if os.name == "posix":
        path.chmod(0o600)


def _require_existing_private_database(path: Path) -> None:
    try:
        existing = path.lstat()
    except OSError as exc:
        raise ValueError(f"Unable to inspect local history database ({exc.__class__.__name__})") from None
    if not stat.S_ISREG(existing.st_mode):
        raise ValueError("History database path must be a regular file, not a symlink or special filesystem entry")
    if os.name == "posix":
        path.chmod(0o600)


def _connect(path: Path) -> tuple[apsw.Connection, apsw.Cursor]:
    version = tuple(int(part) for part in apsw.sqlitelibversion().split(".")[:3])
    if version < (3, 37, 0):
        raise RuntimeError("APSW must provide SQLite 3.37 or newer for STRICT tables")
    connection = apsw.Connection(str(path))
    try:
        # Apply connection-scoped APSW recommendations; no process-global logging hooks.
        for configure in (
            apsw.bestpractice.connection_busy_timeout,
            apsw.bestpractice.connection_wal,
            apsw.bestpractice.connection_enable_foreign_keys,
            apsw.bestpractice.connection_dqs,
            apsw.bestpractice.connection_optimize,
            apsw.bestpractice.connection_recursive_triggers,
        ):
            configure(connection)
        cursor = connection.cursor()
        cursor.execute("PRAGMA trusted_schema = OFF")
        cursor.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MS}")
        cursor.execute("PRAGMA synchronous = FULL")
        cursor.execute("PRAGMA secure_delete = ON")
        cursor.execute("PRAGMA wal_autocheckpoint = 1000")
        cursor.execute("PRAGMA journal_size_limit = 1048576")
        mode = cursor.execute("PRAGMA journal_mode").fetchone()[0]
        if str(mode).lower() != "wal":
            raise RuntimeError("History database could not enable WAL journal mode")
        return connection, cursor
    except Exception:
        connection.close()
        raise


def _scalar(cursor: apsw.Cursor, statement: str) -> Any:
    row = cursor.execute(statement).fetchone()
    return row[0] if row else None


def _create_schema(cursor: apsw.Cursor, *, table_name: str = "translation_runs") -> None:
    # table_name is an internal constant; never derived from user input.
    cursor.execute(f"""
        CREATE TABLE {table_name} (
            id INTEGER PRIMARY KEY,
            created_at TEXT NOT NULL
                CHECK(length(created_at) BETWEEN 20 AND 64),
            source_fingerprint TEXT NOT NULL
                CHECK(length(source_fingerprint) = 64
                      AND source_fingerprint NOT GLOB '*[^0-9a-f]*'),
            target_fingerprint TEXT NOT NULL
                CHECK(length(target_fingerprint) = 64
                      AND target_fingerprint NOT GLOB '*[^0-9a-f]*'),
            source_locale TEXT NOT NULL
                CHECK(length(source_locale) BETWEEN 1 AND 255),
            target_locale TEXT NOT NULL
                CHECK(length(target_locale) BETWEEN 1 AND 255),
            provider TEXT NOT NULL
                CHECK(length(provider) BETWEEN 1 AND 128),
            status TEXT NOT NULL
                CHECK(length(status) BETWEEN 1 AND 128)
        ) STRICT
    """)


def _create_guards(cursor: apsw.Cursor) -> None:
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_translation_runs_created_at "
        "ON translation_runs(created_at, id)"
    )
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_translation_runs_source_fingerprint "
        "ON translation_runs(source_fingerprint)"
    )
    cursor.execute("""
        CREATE TRIGGER IF NOT EXISTS translation_runs_no_update
        BEFORE UPDATE ON translation_runs
        BEGIN
            SELECT RAISE(ABORT, 'translation history is append-only');
        END
    """)
    cursor.execute("""
        CREATE TRIGGER IF NOT EXISTS translation_runs_no_delete
        BEFORE DELETE ON translation_runs
        BEGIN
            SELECT RAISE(ABORT, 'translation history is append-only');
        END
    """)


def _migrate(cursor: apsw.Cursor) -> None:
    app_id = int(_scalar(cursor, "PRAGMA application_id") or 0)
    if app_id not in (0, APPLICATION_ID):
        raise ValueError("History database belongs to a different application")
    version = int(_scalar(cursor, "PRAGMA user_version") or 0)
    if version > SCHEMA_VERSION:
        raise ValueError(
            f"History schema version {version} is newer than supported version {SCHEMA_VERSION}"
        )
    if version == SCHEMA_VERSION:
        columns = tuple(
            row[1] for row in cursor.execute("PRAGMA table_info(translation_runs)")
        )
        table_rows = list(cursor.execute(
            "PRAGMA table_list"
        ))
        strict = any(
            row[1] == "translation_runs" and bool(row[5])
            for row in table_rows
        )
        triggers = {
            row[0] for row in cursor.execute(
                "SELECT name FROM sqlite_schema WHERE type='trigger'"
            )
        }
        if (
            columns != _EXPECTED_COLUMNS
            or not strict
            or not {"translation_runs_no_update", "translation_runs_no_delete"} <= triggers
        ):
            raise ValueError("History database schema does not match the supported version")
        return

    cursor.execute("BEGIN IMMEDIATE")
    try:
        existing = _scalar(
            cursor,
            "SELECT count(*) FROM sqlite_schema WHERE type='table' AND name='translation_runs'",
        )
        if existing:
            legacy_columns = tuple(
                row[1] for row in cursor.execute("PRAGMA table_info(translation_runs)")
            )
            if legacy_columns != _EXPECTED_COLUMNS:
                raise ValueError("Unversioned history database has an unexpected table layout")
            _create_schema(cursor, table_name="translation_runs_v1")
            cursor.execute("""
                INSERT INTO translation_runs_v1
                    (id, created_at, source_fingerprint, target_fingerprint,
                     source_locale, target_locale, provider, status)
                SELECT id, created_at, source_fingerprint, target_fingerprint,
                       source_locale, target_locale, provider, status
                FROM translation_runs
                ORDER BY id
            """)
            cursor.execute("DROP TABLE translation_runs")
            cursor.execute("ALTER TABLE translation_runs_v1 RENAME TO translation_runs")
        else:
            _create_schema(cursor)
        _create_guards(cursor)
        cursor.execute(f"PRAGMA application_id = {APPLICATION_ID}")
        cursor.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        cursor.execute("COMMIT")
    except Exception:
        try:
            cursor.execute("ROLLBACK")
        except apsw.Error:
            pass
        raise


def _secure_sidecars(path: Path) -> None:
    if os.name != "posix":
        return
    for suffix in ("-wal", "-shm"):
        sidecar = Path(f"{path}{suffix}")
        try:
            info = sidecar.lstat()
        except FileNotFoundError:
            continue
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("History database sidecar must be a regular file")
        sidecar.chmod(0o600)


def record_event(
    *, source_fingerprint: str, target_fingerprint: str, source_locale: str,
    target_locale: str, provider: str, status: str,
    database: str | Path | None = None,
) -> Path:
    """Append bounded run metadata; source/target document text and credentials are excluded."""
    _validate_metadata(
        source_fingerprint=source_fingerprint,
        target_fingerprint=target_fingerprint,
        source_locale=source_locale,
        target_locale=target_locale,
        provider=provider,
        status=status,
    )
    path = Path(database).expanduser() if database else default_history_path()
    _prepare_private_database(path)
    connection: apsw.Connection | None = None
    try:
        connection, cursor = _connect(path)
        _migrate(cursor)
        cursor.execute("BEGIN IMMEDIATE")
        try:
            cursor.execute(
                """INSERT INTO translation_runs
                   (created_at, source_fingerprint, target_fingerprint, source_locale,
                    target_locale, provider, status)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (
                    datetime.now(timezone.utc).isoformat(),
                    source_fingerprint, target_fingerprint, source_locale,
                    target_locale, provider, status,
                ),
            )
            cursor.execute("COMMIT")
        except Exception:
            try:
                cursor.execute("ROLLBACK")
            except apsw.Error:
                pass
            raise
        _secure_sidecars(path)
        return path
    except apsw.Error as exc:
        raise RuntimeError(f"Local history database operation failed ({exc.__class__.__name__})") from None
    finally:
        if connection is not None:
            connection.close()
        if os.name == "posix" and path.exists() and not path.is_symlink():
            path.chmod(0o600)


def check_history(database: str | Path | None = None) -> dict[str, Any]:
    """Run SQLite integrity and schema checks without changing the history contents."""
    path = Path(database).expanduser() if database else default_history_path()
    _require_existing_private_database(path)
    connection: apsw.Connection | None = None
    try:
        connection = apsw.Connection(str(path), flags=apsw.SQLITE_OPEN_READWRITE)
        cursor = connection.cursor()
        cursor.execute("PRAGMA trusted_schema = OFF")
        integrity_rows = [row[0] for row in cursor.execute("PRAGMA integrity_check")]
        if integrity_rows != ["ok"]:
            raise ValueError("History database integrity_check reported corruption")
        app_id = int(_scalar(cursor, "PRAGMA application_id") or 0)
        version = int(_scalar(cursor, "PRAGMA user_version") or 0)
        if app_id != APPLICATION_ID or version != SCHEMA_VERSION:
            raise ValueError("History database application/schema version is unsupported; write once to migrate legacy history")
        columns = tuple(row[1] for row in cursor.execute("PRAGMA table_info(translation_runs)"))
        if columns != _EXPECTED_COLUMNS:
            raise ValueError("History database table layout is unsupported")
        run_count = int(_scalar(cursor, "SELECT count(*) FROM translation_runs") or 0)
        journal_mode = str(_scalar(cursor, "PRAGMA journal_mode"))
        return {
            "integrity": "ok",
            "schema_version": version,
            "sqlite_version": apsw.sqlitelibversion(),
            "journal_mode": journal_mode,
            "runs": run_count,
        }
    except apsw.Error as exc:
        raise RuntimeError(f"Local history integrity check failed ({exc.__class__.__name__})") from None
    finally:
        if connection is not None:
            connection.close()


def backup_history(
    destination: str | Path,
    database: str | Path | None = None,
) -> Path:
    """Create a consistent private backup using SQLite's online backup API."""
    source = Path(database).expanduser() if database else default_history_path()
    _require_existing_private_database(source)
    destination_path = Path(destination).expanduser()
    if destination_path.exists() or destination_path.is_symlink():
        raise FileExistsError(f"History backup destination already exists: {destination_path}")
    destination_path.parent.mkdir(parents=True, exist_ok=True)
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(destination_path, flags, 0o600)
    os.close(descriptor)

    source_connection: apsw.Connection | None = None
    destination_connection: apsw.Connection | None = None
    try:
        source_connection = apsw.Connection(str(source))
        destination_connection = apsw.Connection(str(destination_path))
        with destination_connection.backup("main", source_connection, "main") as backup:
            while not backup.done:
                backup.step(128)
        if os.name == "posix":
            destination_path.chmod(0o600)
        check_history(destination_path)
        return destination_path
    except Exception as exc:
        try:
            destination_path.unlink()
        except OSError:
            pass
        if isinstance(exc, apsw.Error):
            raise RuntimeError(f"Local history backup failed ({exc.__class__.__name__})") from None
        raise
    finally:
        if destination_connection is not None:
            destination_connection.close()
        if source_connection is not None:
            source_connection.close()
