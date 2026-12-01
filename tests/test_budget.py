import asyncio
import httpx
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import AsyncMock, patch

import app.main as main


class CloudBudgetTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Path(self.temp.name) / "usage.sqlite3"
        self.env = patch.dict(os.environ, {
            "USAGE_DB_PATH": str(self.db),
            "SESSIONS_DB_PATH": str(Path(self.temp.name) / "sessions.sqlite3"),
            "CLOUD_INPUT_COST_PER_1M": "2",
            "CLOUD_OUTPUT_COST_PER_1M": "10",
            "CLOUD_MAX_REQUEST_COST_USD": "0.05",
            "CLOUD_MONTHLY_BUDGET_USD": "10",
            "CLOUD_MAX_OUTPUT_TOKENS": "1024",
        })
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def test_cloud_fails_closed_without_both_budget_limits(self):
        os.environ["CLOUD_MAX_REQUEST_COST_USD"] = ""
        os.environ["CLOUD_MONTHLY_BUDGET_USD"] = ""
        with self.assertRaises(main.CloudBudgetBlocked) as caught:
            main.reserve_cloud_budget("system", "message")
        self.assertEqual(caught.exception.reason, "cloud_budget_not_configured")

    def test_output_token_cap_keeps_request_under_per_request_budget(self):
        os.environ["CLOUD_MAX_REQUEST_COST_USD"] = "0.001"
        reservation_id, output_tokens, reserved_cost = main.reserve_cloud_budget("s", "m")
        self.assertGreater(output_tokens, 0)
        self.assertLessEqual(output_tokens, 86)
        self.assertLessEqual(reserved_cost, 0.001)
        main.release_cloud_reservation(reservation_id)

    def test_monthly_spend_blocks_before_provider_call(self):
        with closing(sqlite3.connect(self.db)) as connection, connection:
            main.ensure_usage_tables(connection)
            connection.execute(
                "INSERT INTO cloud_usage (timestamp, model, route_reason, prompt_tokens, completion_tokens, total_tokens, estimated_cost_usd) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (main.utc_now(), "test-model", "previous", 1, 1, 2, 9.99995),
            )
        with self.assertRaises(main.CloudBudgetBlocked) as caught:
            main.reserve_cloud_budget("s", "m")
        self.assertEqual(caught.exception.reason, "monthly_budget_exceeded")

    def test_reservations_prevent_concurrent_requests_exceeding_monthly_cap(self):
        os.environ["CLOUD_MAX_REQUEST_COST_USD"] = "0.001"
        os.environ["CLOUD_MONTHLY_BUDGET_USD"] = "0.001"
        reservation_id, _, reserved_cost = main.reserve_cloud_budget("s", "m")
        self.assertGreater(reserved_cost, 0)
        self.assertLessEqual(reserved_cost, 0.001)
        with self.assertRaises(main.CloudBudgetBlocked) as caught:
            main.reserve_cloud_budget("s", "m")
        self.assertEqual(caught.exception.reason, "monthly_budget_exceeded")
        main.release_cloud_reservation(reservation_id)

    def test_known_usage_releases_reservation_and_unknown_cost_keeps_it(self):
        reservation_id, _, _ = main.reserve_cloud_budget("s", "m")
        main.record_cloud_usage(
            "test-model", "test", {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
            0.00007, reservation_id,
        )
        summary = main.cloud_usage_summary()
        self.assertEqual(summary["requests"], 1)
        self.assertEqual(summary["budget"]["reserved_requests"], 0)

        unknown_id, _, _ = main.reserve_cloud_budget("s", "m")
        main.record_cloud_usage(
            "test-model", "test", {"prompt_tokens": None, "completion_tokens": None, "total_tokens": None},
            None, unknown_id,
        )
        self.assertEqual(main.cloud_usage_summary()["budget"]["reserved_requests"], 1)

    def test_unconfigured_budget_routes_locally_without_calling_cloud(self):
        os.environ["CLOUD_MAX_REQUEST_COST_USD"] = ""
        os.environ["CLOUD_MONTHLY_BUDGET_USD"] = ""
        local = AsyncMock(return_value="local answer")
        cloud = AsyncMock()
        request = main.ChatRequest(
            message="Compare approaches for a small local check.",
            allow_cloud=True,
        )
        with patch.object(main, "ask_ollama", local), \
             patch.object(main, "ask_cloud", cloud), \
             patch.object(main, "MODE", "hybrid"), \
             patch.object(main, "CLOUD_BASE_URL", "http://mock.invalid/v1"), \
             patch.object(main, "CLOUD_MODEL", "mock-model"), \
             patch.object(main, "CLOUD_API_KEY", "test-key"):
            result = asyncio.run(main.chat(request, None))
        self.assertEqual(result["provider"], "ollama")
        self.assertEqual(result["route_reason"], "cloud_budget_not_configured_local_used")
        local.assert_awaited_once()
        cloud.assert_not_awaited()

    def test_sensitive_request_stays_local_without_sensitive_approval(self):
        local = AsyncMock(return_value="local answer")
        cloud = AsyncMock()
        request = main.ChatRequest(
            message="Synthetic test contact test@example.com.",
            allow_cloud=True,
            allow_sensitive_cloud=False,
        )
        with patch.object(main, "ask_ollama", local), \
             patch.object(main, "ask_cloud", cloud):
            result = asyncio.run(main.chat(request, None))
        self.assertEqual(result["provider"], "ollama")
        self.assertIn("email address", result["sensitivity_flags"])
        local.assert_awaited_once()
        cloud.assert_not_awaited()

    def test_sensitive_cloud_request_requires_both_approvals(self):
        self.assertEqual(main.classify_complexity("Compare approaches for this synthetic contact: test@example.com.")[0], "complex")
        cloud = AsyncMock(return_value=("cloud answer", {
            "prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15,
        }))
        request = main.ChatRequest(
            message="Compare approaches for this synthetic contact: test@example.com.",
            system="Reply briefly.",
            allow_cloud=True,
            allow_sensitive_cloud=True,
        )
        with patch.object(main, "ask_cloud", cloud), \
             patch.object(main, "MODE", "hybrid"), \
             patch.object(main, "CLOUD_BASE_URL", "http://mock.invalid/v1"), \
             patch.object(main, "CLOUD_MODEL", "mock-model"), \
             patch.object(main, "CLOUD_API_KEY", "test-key"):
            result = asyncio.run(asyncio.wait_for(main.chat(request, None), timeout=5))
        self.assertEqual(result["provider"], "cloud")
        self.assertIn("email address", result["sensitivity_flags"])
        cloud.assert_awaited_once()

    def test_cloud_connect_failure_falls_back_locally_and_releases_budget(self):
        local = AsyncMock(return_value="local fallback")
        cloud = AsyncMock(side_effect=httpx.ConnectError("mock offline"))
        request = main.ChatRequest(
            message="Compare approaches for a local service health check.",
            allow_cloud=True,
        )
        with patch.object(main, "ask_ollama", local), \
             patch.object(main, "ask_cloud", cloud), \
             patch.object(main, "MODE", "hybrid"), \
             patch.object(main, "CLOUD_BASE_URL", "http://mock.invalid/v1"), \
             patch.object(main, "CLOUD_MODEL", "mock-model"), \
             patch.object(main, "CLOUD_API_KEY", "test-key"):
            result = asyncio.run(asyncio.wait_for(main.chat(request, None), timeout=5))
        self.assertEqual(result["provider"], "ollama")
        self.assertEqual(result["route_reason"], "cloud_unavailable_local_fallback")
        self.assertEqual(main.cloud_usage_summary()["budget"]["reserved_requests"], 0)
        local.assert_awaited_once()
        cloud.assert_awaited_once()

    def test_dual_provider_failure_returns_sanitized_categories_without_retry(self):
        local = AsyncMock(side_effect=httpx.ConnectError("LOCAL_PRIVATE_DETAIL"))
        cloud = AsyncMock(side_effect=httpx.ConnectError("CLOUD_PRIVATE_DETAIL"))
        request = main.ChatRequest(
            message="Compare several architecture options, analyze the tradeoffs, and recommend a detailed plan.",
            allow_cloud=True,
        )
        with patch.object(main, "ask_ollama", local), \
             patch.object(main, "ask_cloud", cloud), \
             patch.object(main, "MODE", "hybrid"), \
             patch.object(main, "CLOUD_BASE_URL", "http://mock.invalid/v1"), \
             patch.object(main, "CLOUD_MODEL", "mock-model"), \
             patch.object(main, "CLOUD_API_KEY", "test-key"):
            with self.assertRaises(main.HTTPException) as caught:
                asyncio.run(asyncio.wait_for(main.chat(request, None), timeout=5))
        detail = str(caught.exception.detail)
        self.assertIn("connection_failed", detail)
        self.assertNotIn("LOCAL_PRIVATE_DETAIL", detail)
        self.assertNotIn("CLOUD_PRIVATE_DETAIL", detail)
        local.assert_awaited_once()
        cloud.assert_awaited_once()

    def test_ui_approval_controls_are_separate_and_unchecked_by_default(self):
        html = (main.WEB_DIR / "index.html").read_text(encoding="utf-8")
        self.assertIn('id="allowCloud" type="checkbox"', html)
        self.assertIn('id="allowSensitiveCloud" type="checkbox"', html)
        self.assertIn('allow_cloud:$("allowCloud").checked', html)
        self.assertIn('allow_sensitive_cloud:$("allowSensitiveCloud").checked', html)
        self.assertNotIn('id="allowCloud" type="checkbox" checked', html)
        self.assertNotIn('id="allowSensitiveCloud" type="checkbox" checked', html)


if __name__ == "__main__":
    unittest.main()
