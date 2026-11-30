# Local SQLite history

## Storage choice

SkillTether uses APSW (Another Python SQLite Wrapper) with its bundled SQLite library. APSW exposes SQLite's full API and provides access to newer SQLite builds and features while keeping the database a normal SQLite file. This is a more capable SQLite interface, not a network database server or a proprietary file format.

## Schema and durability

The default database is `~/.skilltether/history.sqlite3`. The current `translation_runs` table uses a versioned SQLite STRICT schema and stores only:

- Creation timestamp.
- Source and target package SHA-256 fingerprints.
- Source and target BCP 47 tags.
- Provider name and run status.

It never stores document text, translation payloads, or credentials. A successful first write transactionally migrates the former unversioned schema while preserving row IDs and existing metadata. Invalid legacy rows cause the transaction to roll back, leaving the old table intact.

Connections enable WAL, a bounded five-second busy timeout, full synchronous durability, trusted-schema restrictions, secure-delete, and SQLite's recommended foreign-key/DQS/optimization settings. Update/delete triggers make the history table append-only through ordinary SQL operations. POSIX database and WAL/SHM files are restricted to owner-only permissions.

WAL is designed for local filesystems. Do not place this database on a shared network filesystem. SQLite remains single-writer; WAL improves reader/writer coexistence but does not turn it into a multi-writer server.

## Maintenance commands

Check the SQLite integrity and schema:

```sh
skilltether history-check
skilltether history-check --json
```

Create a consistent backup. The destination must be new:

```sh
skilltether history-backup \
  --out ~/.skilltether/backups/history-2026-11-30.sqlite3
```

The backup uses SQLite's online backup API, so it remains consistent with WAL activity. It refuses to overwrite an existing destination.

## Trust limits

Append-only triggers are an application-level guard, not a cryptographic audit log. A user with full write access to the database can alter its schema or bytes. The local history file is not HMAC-signed and does not authenticate reviewers. Back up the database through the CLI; do not copy only the main file while a WAL database is active.
