"""Back up and migrate only this project's Persona task table to new read-only jobs."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
DATABASE = ROOT / "data" / "sessions.sqlite3"
BACKUP_ROOT = ROOT / "backups"
ALLOWED_TYPES = (
    "redmi_fastboot_read_only_audit",
    "todo_summary",
    "database_integrity_check",
    "dependency_status",
    "approved_source_inventory",
    "r6080_read_only_audit",
    "rea_health_status",
)
TABLE_SQL = """CREATE TABLE persona_background_jobs_new (
    id TEXT PRIMARY KEY,
    job_type TEXT NOT NULL CHECK(job_type IN (
        'redmi_fastboot_read_only_audit', 'todo_summary', 'database_integrity_check', 'dependency_status', 'approved_source_inventory', 'r6080_read_only_audit', 'rea_health_status')),
    status TEXT NOT NULL CHECK(status IN ('queued', 'running', 'succeeded', 'failed', 'cancelled')),
    payload_json TEXT NOT NULL,
    result_json TEXT,
    error_text TEXT,
    attempts INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT
)"""


def main() -> int:
    if not DATABASE.is_file():
        raise SystemExit("Stopped: the fixed Persona sessions database was not found.")

    BACKUP_ROOT.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup_path = BACKUP_ROOT / f"sessions-before-read-only-jobs-{stamp}.sqlite3"
    with sqlite3.connect(str(DATABASE), timeout=15) as source, \
            sqlite3.connect(str(backup_path), timeout=15) as target:
        source.backup(target)
    with sqlite3.connect(str(backup_path), timeout=10) as backup:
        backup_check = backup.execute("PRAGMA quick_check").fetchone()[0]
    if backup_check != "ok":
        backup_path.unlink(missing_ok=True)
        raise SystemExit("Stopped: the pre-migration database backup failed its integrity check.")

    conn = sqlite3.connect(str(DATABASE), timeout=15)
    conn.row_factory = sqlite3.Row
    try:
        exists = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='persona_background_jobs'"
        ).fetchone()
        if not exists:
            print(f"No task table exists yet; the new application will create it. Backup: {backup_path}")
            return 0
        schema = (exists["sql"] or "").lower()
        if all(job_type in schema for job_type in ALLOWED_TYPES):
            print(f"Task table already supports the fixed read-only jobs. Backup: {backup_path}")
            return 0

        existing_types = {
            row[0] for row in conn.execute("SELECT DISTINCT job_type FROM persona_background_jobs")
        }
        unexpected = existing_types.difference(ALLOWED_TYPES)
        if unexpected:
            raise SystemExit("Stopped: the existing task table contains a type outside the migration allowlist.")
        active = conn.execute(
            "SELECT COUNT(*) FROM persona_background_jobs WHERE status IN ('queued','running')"
        ).fetchone()[0]
        if active:
            raise SystemExit("Stopped: finish or cancel queued tasks before migrating the task table.")

        old_count = conn.execute("SELECT COUNT(*) FROM persona_background_jobs").fetchone()[0]
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("ALTER TABLE persona_background_jobs RENAME TO persona_background_jobs_before_job_types")
        conn.execute(TABLE_SQL)
        conn.execute(
            "INSERT INTO persona_background_jobs_new "
            "(id, job_type, status, payload_json, result_json, error_text, attempts, "
            "created_at, updated_at, started_at, finished_at) "
            "SELECT id, job_type, status, payload_json, result_json, error_text, attempts, "
            "created_at, updated_at, started_at, finished_at "
            "FROM persona_background_jobs_before_job_types"
        )
        conn.execute("DROP TABLE persona_background_jobs_before_job_types")
        conn.execute("ALTER TABLE persona_background_jobs_new RENAME TO persona_background_jobs")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_persona_background_jobs_status "
            "ON persona_background_jobs(status, created_at)"
        )
        new_count = conn.execute("SELECT COUNT(*) FROM persona_background_jobs").fetchone()[0]
        if new_count != old_count:
            raise RuntimeError("The task row count changed during migration.")
        foreign_key_errors = conn.execute("PRAGMA foreign_key_check").fetchall()
        quick_check = conn.execute("PRAGMA quick_check").fetchone()[0]
        if foreign_key_errors or quick_check != "ok":
            raise RuntimeError("Post-migration database integrity verification failed.")
        conn.commit()
        print(f"MIGRATION=complete; task_rows={new_count}; quick_check={quick_check}")
        print(f"BACKUP={backup_path}")
        return 0
    except BaseException:
        if conn.in_transaction:
            conn.rollback()
        raise
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
