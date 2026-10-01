#!/usr/bin/env python3
"""Execute shipped SQLite statements; not a substitute for async Rust/SQLx tests."""
from __future__ import annotations

import concurrent.futures
import hashlib
import json
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STATE = ROOT / 'codex-rs/state'
RUNTIME = STATE / 'src/runtime/memory_hardening'
SQL = (STATE / 'memory_hardening_migrations/0001_usage_and_leases.sql').read_text(encoding="utf-8")
MAX = 2**63 - 1
LEDGER = '''CREATE TABLE IF NOT EXISTS _mcr_memory_migrations (
version INTEGER PRIMARY KEY CHECK (version > 0),
sql BLOB NOT NULL CHECK (typeof(sql) = 'blob'), applied_at INTEGER NOT NULL)'''


def execute_statements(connection: sqlite3.Connection, script: str) -> None:
    """Unlike executescript, this never commits the caller's transaction."""
    statement = ''
    for line in script.splitlines(keepends=True):
        statement += line
        if sqlite3.complete_statement(statement):
            connection.execute(statement)
            statement = ''
    if statement.strip():
        connection.execute(statement)


def initialize(path: str = ':memory:') -> sqlite3.Connection:
    connection = sqlite3.connect(path, isolation_level=None, timeout=5)
    for migration in sorted((STATE / 'memory_migrations').glob('*.sql')):
        execute_statements(connection, migration.read_text(encoding="utf-8"))
    connection.execute('CREATE TABLE _sqlx_migrations (version INTEGER PRIMARY KEY, checksum BLOB)')
    connection.execute('INSERT INTO _sqlx_migrations VALUES (1, ?)', (b'unchanged-upstream-checksum',))
    return connection


def apply_fork(connection: sqlite3.Connection) -> None:
    """SQL-level model of the independently tested Rust ledger transaction."""
    connection.execute('BEGIN IMMEDIATE')
    try:
        connection.execute(LEDGER)
        rows = connection.execute('SELECT version, sql FROM _mcr_memory_migrations ORDER BY version').fetchall()
        for version, content in rows:
            if version == 1 and content != SQL.encode():
                raise ValueError('immutable migration drift')
        if not any(version == 1 for version, _ in rows):
            if rows:
                raise ValueError('missing predecessor')
            execute_statements(connection, SQL)
            connection.execute('INSERT INTO _mcr_memory_migrations VALUES (1, ?, unixepoch())', (SQL.encode(),))
        connection.execute('COMMIT')
    except BaseException:
        connection.execute('ROLLBACK')
        raise


class MemorySqlTests(unittest.TestCase):
    def setUp(self) -> None:
        self.db = initialize()

    def tearDown(self) -> None:
        self.db.close()

    def output(self, count=None, last=None, watermark=10, thread='a') -> None:
        self.db.execute('''INSERT INTO stage1_outputs
        (thread_id, source_updated_at, raw_memory, rollout_summary, generated_at, usage_count, last_usage)
        VALUES (?, ?, 'private memory', 'summary', 10, ?, ?)''', (thread, watermark, count, last))

    def job(self, token='owner', status='running', watermark=10, lease=200) -> None:
        self.db.execute('''INSERT INTO jobs (kind, job_key, status, ownership_token,
        input_watermark, retry_remaining, lease_until) VALUES ('stage1', 'a', ?, ?, ?, 3, ?)''',
                        (status, token, watermark, lease))

    def test_all_historical_migration_bytes_preserved(self):
        baseline = json.loads((ROOT / 'scripts/release/migration_baseline.json').read_text(encoding="utf-8"))['sha256']
        for path, checksum in baseline.items():
            with self.subTest(path=path):
                self.assertEqual(hashlib.sha256((ROOT / path).read_bytes()).hexdigest(), checksum)

    def test_idempotent_upgrade_preserves_text_and_upstream_ledger(self):
        self.output(MAX, 100)
        self.job()
        self.db.execute('UPDATE stage1_outputs SET usage_count = usage_count + 1')
        self.assertEqual(self.db.execute('SELECT typeof(usage_count) FROM stage1_outputs').fetchone()[0], 'real')
        before = self.db.execute('SELECT * FROM _sqlx_migrations').fetchall()
        apply_fork(self.db)
        apply_fork(self.db)
        self.assertEqual(self.db.execute('SELECT * FROM _sqlx_migrations').fetchall(), before)
        self.assertEqual(self.db.execute('SELECT usage_count, typeof(usage_count), raw_memory FROM stage1_outputs').fetchone(), (MAX, 'integer', 'private memory'))
        self.assertEqual(self.db.execute('SELECT count(*) FROM _mcr_memory_migrations').fetchone()[0], 1)
        self.assertEqual(self.db.execute('PRAGMA integrity_check').fetchone()[0], 'ok')

    def test_failure_rolls_back_entire_migration(self):
        self.output(MAX, 100)
        self.db.execute('UPDATE stage1_outputs SET usage_count = usage_count + 1')
        self.db.execute('CREATE INDEX idx_mcr_memory_running_leases ON jobs(kind)')
        with self.assertRaises(sqlite3.OperationalError):
            apply_fork(self.db)
        self.assertEqual(self.db.execute('SELECT typeof(usage_count) FROM stage1_outputs').fetchone()[0], 'real')
        self.assertEqual(self.db.execute("SELECT count(*) FROM sqlite_master WHERE name = '_mcr_memory_migrations'").fetchone()[0], 0)

    def test_migration_drift_and_missing_predecessor_fail_closed(self):
        apply_fork(self.db)
        self.db.execute("UPDATE _mcr_memory_migrations SET sql = X'00'")
        with self.assertRaisesRegex(ValueError, 'drift'):
            apply_fork(self.db)
        self.db.execute('DELETE FROM _mcr_memory_migrations')
        self.db.execute("INSERT INTO _mcr_memory_migrations VALUES (2, X'00', 0)")
        with self.assertRaisesRegex(ValueError, 'predecessor'):
            apply_fork(self.db)

    def test_future_version_keeps_valid_predecessor(self):
        apply_fork(self.db)
        self.db.execute("INSERT INTO _mcr_memory_migrations VALUES (2, X'00', 0)")
        apply_fork(self.db)
        self.assertEqual(self.db.execute('SELECT count(*) FROM _mcr_memory_migrations').fetchone()[0], 2)

    def test_usage_saturates_and_clock_never_moves_backwards(self):
        self.output(MAX, 500)
        query = (RUNTIME / 'record_usage.sql').read_text(encoding="utf-8")
        for now in (100, 200, 600):
            self.db.execute(query, (now, now, 'a'))
        self.assertEqual(self.db.execute('SELECT usage_count, typeof(usage_count), last_usage FROM stage1_outputs').fetchone(), (MAX, 'integer', 600))

    def test_null_negative_repeated_and_missing_usage(self):
        query = (RUNTIME / 'record_usage.sql').read_text(encoding="utf-8")
        self.output()
        for _ in range(2):
            self.assertEqual(self.db.execute(query, (100, 100, 'a')).rowcount, 1)
        self.assertEqual(self.db.execute('SELECT usage_count, last_usage FROM stage1_outputs').fetchone(), (2, 100))
        self.db.execute('UPDATE stage1_outputs SET usage_count = -10')
        self.db.execute(query, (100, 100, 'a'))
        self.assertEqual(self.db.execute('SELECT usage_count FROM stage1_outputs').fetchone()[0], 1)
        self.assertEqual(self.db.execute(query, (100, 100, 'missing')).rowcount, 0)

    def test_completion_checks_owner_running_state_and_claimed_watermark(self):
        self.job()
        query = (RUNTIME / 'complete_stage1.sql').read_text(encoding="utf-8")
        self.assertEqual(self.db.execute(query, (300, 'stage1', 'a', 'other', 10)).rowcount, 0)
        self.assertEqual(self.db.execute(query, (300, 'stage1', 'a', 'owner', 11)).rowcount, 0)
        self.assertEqual(self.db.execute(query, (300, 'stage1', 'a', 'owner', 10)).rowcount, 1)
        self.assertEqual(self.db.execute(query, (300, 'stage1', 'a', 'owner', 10)).rowcount, 0)
        self.assertEqual(self.db.execute('SELECT status, lease_until, last_success_watermark FROM jobs').fetchone(), ('done', None, 10))

    def test_stale_no_output_does_not_delete_newer_memory(self):
        self.output(watermark=11)
        query = (RUNTIME / 'delete_stale_output.sql').read_text(encoding="utf-8")
        self.assertEqual(self.db.execute(query, ('a', 10)).rowcount, 0)
        self.assertEqual(self.db.execute(query, ('a', 11)).rowcount, 1)

    def test_heartbeat_is_owned_and_monotonic(self):
        self.job(lease=500)
        query = (RUNTIME / 'heartbeat.sql').read_text(encoding="utf-8")
        self.assertEqual(self.db.execute(query, (600, 600, 'stage1', 'a', 'other')).rowcount, 0)
        self.db.execute(query, (100, 100, 'stage1', 'a', 'owner'))
        self.assertEqual(self.db.execute('SELECT lease_until FROM jobs').fetchone()[0], 500)
        self.db.execute(query, (600, 600, 'stage1', 'a', 'owner'))
        self.assertEqual(self.db.execute('SELECT lease_until FROM jobs').fetchone()[0], 600)

    def test_two_bootstrappers_serialize_without_duplicate_ledger_entries(self):
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / 'memory.sqlite')
            initial = initialize(path)
            initial.close()
            barrier = threading.Barrier(2)
            def worker():
                connection = sqlite3.connect(path, isolation_level=None, timeout=5)
                try:
                    barrier.wait(timeout=5)
                    apply_fork(connection)
                finally:
                    connection.close()
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
                futures = [executor.submit(worker) for _ in range(2)]
                for future in futures:
                    future.result(timeout=10)
            connection = sqlite3.connect(path)
            try:
                self.assertEqual(connection.execute('SELECT count(*) FROM _mcr_memory_migrations').fetchone()[0], 1)
            finally:
                connection.close()

    def test_v1_and_v2_migration_stores_remain_independent(self):
        other = initialize()
        try:
            self.output()
            apply_fork(self.db)
            apply_fork(other)
            self.assertEqual(other.execute('SELECT count(*) FROM stage1_outputs').fetchone()[0], 0)
            self.assertEqual(self.db.execute('SELECT count(*) FROM stage1_outputs').fetchone()[0], 1)
        finally:
            other.close()


if __name__ == '__main__':
    unittest.main()
