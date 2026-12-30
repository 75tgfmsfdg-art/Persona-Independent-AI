from __future__ import annotations

import hashlib
import os
import sqlite3
import subprocess
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

import app.main as main
from app import maintenance_jobs


class ReadOnlyMaintenanceJobTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.todo = self.root / "TODO.md"
        self.sessions = self.root / "sessions.sqlite3"
        self.usage = self.root / "usage.sqlite3"

    def tearDown(self):
        self.temp.cleanup()

    def _create_databases(self):
        with closing(sqlite3.connect(self.sessions)) as conn, conn:
            main.ensure_session_tables(conn)
            conn.execute(
                "INSERT INTO persona_knowledge_notes "
                "(id,title,content,source,verification_status,status,created_at,updated_at) "
                "VALUES ('1','Private title','SECRET_CANARY','test','unverified','draft','now','now')"
            )
            conn.execute("INSERT INTO chat_sessions VALUES ('s1','Private chat','now','now')")
            conn.execute(
                "INSERT INTO chat_messages(session_id,role,content,created_at) "
                "VALUES ('s1','user','SECRET_CANARY','now')"
            )
        with closing(sqlite3.connect(self.usage)) as conn, conn:
            conn.execute("CREATE TABLE usage_placeholder (id INTEGER PRIMARY KEY)")

    def test_todo_summary_is_bounded_and_scrubs_local_paths_and_token_values(self):
        items = [f"- [ ] pending item {index}" for index in range(15)]
        self.todo.write_text(
            "# Project\n## Current work\n- [x] completed item\n"
            + "- [ ] review C:\\Users\\example\\.env token=SECRET_CANARY\n"
            + "\n".join(items)
            + "\n",
            encoding="utf-8",
        )
        with patch.object(maintenance_jobs, "MASTER_TODO_FILE", self.todo):
            result = maintenance_jobs.summarize_master_todo()

        self.assertEqual(result["state"], "ok")
        self.assertEqual(result["completed_count"], 1)
        self.assertEqual(result["open_count"], 16)
        self.assertEqual(len(result["open_items"]), maintenance_jobs.MAX_TODO_ITEMS)
        self.assertTrue(result["open_items_truncated"])
        self.assertNotIn("SECRET_CANARY", str(result))
        self.assertNotIn(r"C:\Users\example", str(result))
        self.assertLess(len(str(result)), 10000)

    def test_database_check_is_read_only_and_does_not_return_row_contents(self):
        self._create_databases()
        before = {
            str(path): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in (self.sessions, self.usage)
        }
        with patch.dict(os.environ, {
            "SESSIONS_DB_PATH": str(self.sessions),
            "USAGE_DB_PATH": str(self.usage),
        }):
            result = maintenance_jobs.check_local_database_integrity()
        after = {
            str(path): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in (self.sessions, self.usage)
        }

        self.assertEqual(result["state"], "ok")
        self.assertEqual(result["databases"]["sessions"]["quick_check"], "ok")
        self.assertEqual(result["databases"]["usage"]["quick_check"], "ok")
        self.assertEqual(result["knowledge_note_counts"]["draft"], 1)
        self.assertFalse(result["content_read"])
        self.assertNotIn("SECRET_CANARY", str(result))
        self.assertEqual(before, after)

    def test_missing_usage_database_is_expected_in_local_only_mode(self):
        with closing(sqlite3.connect(self.sessions)) as conn, conn:
            main.ensure_session_tables(conn)
        with patch.dict(os.environ, {
            "SESSIONS_DB_PATH": str(self.sessions),
            "USAGE_DB_PATH": str(self.usage),
            "AI_MODE": "local",
        }):
            result = maintenance_jobs.check_local_database_integrity()
        self.assertEqual(result["state"], "ok")
        self.assertEqual(result["databases"]["sessions"]["quick_check"], "ok")
        self.assertEqual(result["databases"]["usage"]["state"], "not_required_local_mode")
        self.assertFalse(self.usage.exists())
        self.assertFalse(result["content_read"])

    def test_source_inventory_is_fixed_bounded_and_metadata_only(self):
        (self.root / "app").mkdir()
        (self.root / "scripts").mkdir()
        (self.root / "docs" / "persona-library" / "approved").mkdir(parents=True)
        (self.root / "docs" / "reports").mkdir(parents=True)
        (self.root / "app" / "main.py").write_text("SECRET_CANARY", encoding="utf-8")
        (self.root / "scripts" / "setup.ps1").write_text("secret script content", encoding="utf-8")
        (self.root / "docs" / "persona-library" / "approved" / "guide.md").write_text("private body", encoding="utf-8")
        (self.root / "docs" / "reports" / "private.md").write_text("excluded report", encoding="utf-8")
        (self.root / ".env").write_text("API_KEY=SECRET_CANARY", encoding="utf-8")
        (self.root / "data").mkdir()
        (self.root / "data" / "sessions.sqlite3").write_text("PRIVATE_DATABASE", encoding="utf-8")
        with patch.object(maintenance_jobs, "APP_ROOT", self.root):
            result = maintenance_jobs.inventory_approved_project_sources()

        paths = {item["path"] for item in result["files"]}
        self.assertEqual(result["state"], "ok")
        self.assertTrue({"app/main.py", "scripts/setup.ps1", "docs/persona-library/approved/guide.md"}.issubset(paths))
        self.assertNotIn("docs/reports/private.md", paths)
        self.assertNotIn(".env", paths)
        self.assertNotIn("data/sessions.sqlite3", paths)
        self.assertFalse(result["file_contents_read"])
        self.assertFalse(result["network_used"])
        self.assertFalse(result["changes_made"])
        self.assertNotIn("SECRET_CANARY", str(result))
        self.assertNotIn("private body", str(result))

    def test_source_inventory_output_is_capped(self):
        (self.root / "app").mkdir()
        for index in range(3):
            (self.root / "app" / f"file{index}.py").write_text("x", encoding="utf-8")
        with patch.object(maintenance_jobs, "APP_ROOT", self.root), \
                patch.object(maintenance_jobs, "MAX_INVENTORY_LISTED_FILES", 1):
            result = maintenance_jobs.inventory_approved_project_sources()
        self.assertEqual(result["file_count"], 3)
        self.assertEqual(result["listed_file_count"], 1)
        self.assertTrue(result["listing_truncated"])

    def test_dispatch_rejects_unlisted_job_types(self):
        with self.assertRaises(ValueError):
            maintenance_jobs.run_allowed_read_only_job("arbitrary_command")

    def test_rea_handshake_projection_discards_instructions_and_capabilities(self):
        result = SimpleNamespace(
            protocol_version="2025-11-25",
            server_info=SimpleNamespace(name="rea", version="6.10.1"),
            instructions="UNTRUSTED_SERVER_INSTRUCTIONS",
            capabilities={"tools": "UNREQUESTED_TOOL_CATALOG"},
        )
        projected = maintenance_jobs._sanitize_rea_initialize_result(result)
        self.assertEqual(projected, {
            "state": "ok",
            "rea_version": "6.10.1",
            "protocol_version": "2025-11-25",
        })
        self.assertNotIn("UNTRUSTED_SERVER_INSTRUCTIONS", str(projected))
        self.assertNotIn("UNREQUESTED_TOOL_CATALOG", str(projected))

    def test_rea_health_job_is_bounded_and_does_not_echo_handshake_errors(self):
        with patch.object(
            maintenance_jobs,
            "_rea_mcp_initialize",
            new=AsyncMock(return_value={
                "state": "ok", "rea_version": "6.10.1", "protocol_version": "2025-11-25",
                "instructions": "MUST NOT LEAK",
            }),
        ):
            result = maintenance_jobs.check_rea_health_status()
        self.assertEqual(result["state"], "ok")
        self.assertEqual(result["rea_version"], "6.10.1")
        self.assertFalse(result["tool_catalog_requested"])
        self.assertFalse(result["target_data_accessed"])
        self.assertFalse(result["optional_analyzers_checked"])
        self.assertFalse(result["changes_made"])
        self.assertNotIn("MUST NOT LEAK", str(result))

    def test_dependency_status_is_read_only_and_uses_only_project_requirements(self):
        requirements = self.root / "requirements.txt"
        requirements.write_text("fastapi>=0\nmcp==2.4.0\n", encoding="utf-8")
        completed = subprocess.CompletedProcess(
            args=["python", "-m", "pip", "check"], returncode=0,
            stdout="No broken requirements found.\n", stderr="",
        )
        with patch.object(maintenance_jobs, "PROJECT_REQUIREMENTS_FILE", requirements), \
                patch("app.maintenance_jobs.subprocess.run", return_value=completed) as pip_check:
            result = maintenance_jobs.check_project_dependency_status()

        self.assertEqual(result["state"], "ok")
        self.assertEqual(result["direct_requirement_count"], 2)
        self.assertEqual(result["mismatch_count"], 0)
        self.assertEqual(result["pip_check"]["state"], "ok")
        self.assertFalse(result["changes_made"])
        self.assertEqual(pip_check.call_args.args[0][1:], ["-m", "pip", "check"])

    def test_owner_api_queues_and_completes_read_only_jobs(self):
        self._create_databases()
        self.todo.write_text("# TODO\n- [ ] owner follow-up\n", encoding="utf-8")
        owner = {"Authorization": "Bearer test-owner-token"}
        with patch.object(main, "TOKEN", "test-owner-token"), \
                patch.object(maintenance_jobs, "MASTER_TODO_FILE", self.todo), \
                patch.object(maintenance_jobs, "APP_ROOT", self.root), \
                patch.object(maintenance_jobs, "check_rea_health_status", return_value={
                    "state": "ok", "rea_version": "6.10.1", "tool_catalog_requested": False,
                }), \
                patch.dict(os.environ, {
                    "SESSIONS_DB_PATH": str(self.sessions),
                    "USAGE_DB_PATH": str(self.usage),
                }), TestClient(main.app) as client:
            self.assertEqual(client.post("/api/tasks/todo-summary", json={}).status_code, 401)
            self.assertEqual(
                client.post("/api/tasks/todo-summary", headers=owner, json={"path": "C:\\secret"}).status_code,
                422,
            )
            self.assertEqual(
                client.post("/api/tasks/source-inventory", headers=owner, json={"root": "private"}).status_code,
                422,
            )
            for endpoint, expected_type in (
                ("/api/tasks/todo-summary", maintenance_jobs.TODO_SUMMARY_JOB),
                ("/api/tasks/database-integrity", maintenance_jobs.DATABASE_INTEGRITY_JOB),
                ("/api/tasks/dependency-status", maintenance_jobs.DEPENDENCY_STATUS_JOB),
                ("/api/tasks/source-inventory", maintenance_jobs.APPROVED_SOURCE_INVENTORY_JOB),
                ("/api/tasks/rea-health", maintenance_jobs.REA_HEALTH_STATUS_JOB),
            ):
                queued = client.post(endpoint, headers=owner, json={})
                self.assertEqual(queued.status_code, 200)
                task = queued.json()
                self.assertEqual(task["job_type"], expected_type)
                self.assertEqual(task["payload"], {})
                deadline = time.monotonic() + 10
                while time.monotonic() < deadline:
                    current = client.get(f"/api/tasks/{task['id']}", headers=owner).json()
                    if current["status"] in {"succeeded", "failed", "cancelled"}:
                        break
                    time.sleep(0.05)
                self.assertEqual(current["status"], "succeeded", current)
                self.assertIsInstance(current["result"], dict)


if __name__ == "__main__":
    unittest.main()


