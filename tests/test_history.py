from __future__ import annotations

import os
import stat
from pathlib import Path

import apsw
import pytest

from skilltether.history import (
    APPLICATION_ID,
    SCHEMA_VERSION,
    backup_history,
    check_history,
    record_event,
)

SOURCE_HASH = "a" * 64
TARGET_HASH = "b" * 64


def record(database: Path, **overrides) -> Path:
    values = {
        "source_fingerprint": SOURCE_HASH,
        "target_fingerprint": TARGET_HASH,
        "source_locale": "en",
        "target_locale": "fr-CA",
        "provider": "identity",
        "status": "candidate_written",
        "database": database,
    }
    values.update(overrides)
    return record_event(**values)


def query(database: Path, sql: str):
    connection = apsw.Connection(str(database))
    try:
        return list(connection.cursor().execute(sql))
    finally:
        connection.close()


def test_history_contains_only_bounded_run_metadata_and_is_private(tmp_path: Path) -> None:
    database = tmp_path / "private" / "history.sqlite3"
    record(database)

    columns = [row[1] for row in query(database, "PRAGMA table_info(translation_runs)")]
    row = query(
        database,
        "SELECT source_fingerprint, target_fingerprint, source_locale, target_locale, provider, status "
        "FROM translation_runs",
    )[0]

    assert columns == [
        "id", "created_at", "source_fingerprint", "target_fingerprint",
        "source_locale", "target_locale", "provider", "status",
    ]
    assert row == (SOURCE_HASH, TARGET_HASH, "en", "fr-CA", "identity", "candidate_written")
    assert not {"source_text", "target_text", "api_key", "credentials"} & set(columns)
    assert query(database, "PRAGMA application_id")[0][0] == APPLICATION_ID
    assert query(database, "PRAGMA user_version")[0][0] == SCHEMA_VERSION
    assert query(database, "PRAGMA journal_mode")[0][0].lower() == "wal"
    if os.name == "posix":
        assert stat.S_IMODE(database.stat().st_mode) == 0o600


def test_history_migrates_existing_sqlite3_layout_without_losing_rows(tmp_path: Path) -> None:
    database = tmp_path / "legacy.sqlite3"
    connection = apsw.Connection(str(database))
    cursor = connection.cursor()
    cursor.execute("""
        CREATE TABLE translation_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at TEXT NOT NULL,
            source_fingerprint TEXT NOT NULL,
            target_fingerprint TEXT NOT NULL,
            source_locale TEXT NOT NULL,
            target_locale TEXT NOT NULL,
            provider TEXT NOT NULL,
            status TEXT NOT NULL
        )
    """)
    cursor.execute(
        "INSERT INTO translation_runs VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (7, "2026-01-01T00:00:00+00:00", SOURCE_HASH, TARGET_HASH, "en", "fr", "identity", "old_run"),
    )
    connection.close()

    record(database, status="new_run")

    rows = query(database, "SELECT id, status FROM translation_runs ORDER BY id")
    assert rows == [(7, "old_run"), (8, "new_run")]
    assert query(database, "PRAGMA user_version")[0][0] == SCHEMA_VERSION


def test_legacy_migration_rejects_invalid_rows_and_rolls_back(tmp_path: Path) -> None:
    database = tmp_path / "legacy-invalid.sqlite3"
    connection = apsw.Connection(str(database))
    cursor = connection.cursor()
    cursor.execute("""
        CREATE TABLE translation_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at TEXT NOT NULL,
            source_fingerprint TEXT NOT NULL,
            target_fingerprint TEXT NOT NULL,
            source_locale TEXT NOT NULL,
            target_locale TEXT NOT NULL,
            provider TEXT NOT NULL,
            status TEXT NOT NULL
        )
    """)
    cursor.execute(
        "INSERT INTO translation_runs VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (1, "2026-01-01T00:00:00+00:00", "not-a-hash", TARGET_HASH, "en", "fr", "identity", "old_run"),
    )
    connection.close()

    with pytest.raises(RuntimeError, match="ConstraintError"):
        record(database)

    assert query(database, "SELECT source_fingerprint FROM translation_runs")[0][0] == "not-a-hash"
    assert query(database, "PRAGMA user_version")[0][0] == 0


def test_history_is_append_only_at_database_layer(tmp_path: Path) -> None:
    database = tmp_path / "history.sqlite3"
    record(database)
    connection = apsw.Connection(str(database))
    cursor = connection.cursor()
    with pytest.raises(apsw.ConstraintError, match="append-only"):
        cursor.execute("UPDATE translation_runs SET status='changed' WHERE id=1")
    with pytest.raises(apsw.ConstraintError, match="append-only"):
        cursor.execute("DELETE FROM translation_runs WHERE id=1")
    connection.close()


def test_history_check_and_online_backup(tmp_path: Path) -> None:
    database = tmp_path / "history.sqlite3"
    backup = tmp_path / "backup" / "history-copy.sqlite3"
    record(database)
    record(database, provider="http-json")

    checked = check_history(database)
    assert checked["integrity"] == "ok"
    assert checked["schema_version"] == SCHEMA_VERSION
    assert checked["runs"] == 2

    assert backup_history(backup, database) == backup
    assert check_history(backup)["runs"] == 2
    if os.name == "posix":
        assert stat.S_IMODE(backup.stat().st_mode) == 0o600


def test_history_backup_never_overwrites_existing_destination(tmp_path: Path) -> None:
    database = tmp_path / "history.sqlite3"
    backup = tmp_path / "backup.sqlite3"
    record(database)
    backup.write_text("preserve", encoding="utf-8")
    with pytest.raises(FileExistsError):
        backup_history(backup, database)
    assert backup.read_text(encoding="utf-8") == "preserve"


def test_history_rejects_symlink_without_touching_target(tmp_path: Path) -> None:
    victim = tmp_path / "victim.txt"
    victim.write_text("do not modify", encoding="utf-8")
    path = tmp_path / "history.sqlite3"
    try:
        path.symlink_to(victim)
    except OSError:
        pytest.skip("symlink creation is not permitted")

    with pytest.raises(ValueError, match="regular file"):
        record(path)

    assert path.is_symlink()
    assert victim.read_text(encoding="utf-8") == "do not modify"


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="named pipes are not available on this platform")
def test_history_rejects_named_pipe_before_sqlite_open(tmp_path: Path) -> None:
    path = tmp_path / "history.sqlite3"
    os.mkfifo(path)

    with pytest.raises(ValueError, match="regular file"):
        record(path)


@pytest.mark.parametrize(
    "override,match",
    [
        ({"source_fingerprint": "not-a-hash"}, "SHA-256"),
        ({"target_fingerprint": "A" * 64}, "SHA-256"),
        ({"source_locale": "en_US"}, "BCP 47"),
        ({"target_locale": ""}, "BCP 47"),
        ({"source_locale": "en-u"}, "well-formed BCP 47"),
        ({"source_locale": "en-u-ca-gregory-u-nu-latn"}, "well-formed BCP 47"),
        ({"target_locale": "en-US-abcde-abcde"}, "well-formed BCP 47"),
        ({"source_locale": "en-abc-def-ghi-jkl"}, "well-formed BCP 47"),
        ({"provider": "identity\nforged"}, "control characters"),
        ({"provider": "api_key=veryPrivateCredentialValue_123456789"}, "credential material"),
        ({"status": "x" * 129}, "128 printable"),
    ],
)
def test_history_rejects_invalid_metadata(tmp_path: Path, override: dict, match: str) -> None:
    with pytest.raises(ValueError, match=match):
        record(tmp_path / "history.sqlite3", **override)
    assert not (tmp_path / "history.sqlite3").exists()


def test_history_appends_events_without_document_payload_columns(tmp_path: Path) -> None:
    path = tmp_path / "history.sqlite3"
    record(path)
    record(path, provider="http-json", status="candidate_written")
    rows = query(
        path,
        "SELECT source_fingerprint, target_fingerprint, provider FROM translation_runs ORDER BY id",
    )
    assert rows == [
        (SOURCE_HASH, TARGET_HASH, "identity"),
        (SOURCE_HASH, TARGET_HASH, "http-json"),
    ]
