from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import openwrt_router as router


class OpenWrtRouterAuditTests(unittest.TestCase):
    def test_audit_stays_disabled_without_owner_provisioning(self):
        with patch.dict(os.environ, {"OPENWRT_SSH_ENABLED": "false"}, clear=False), \
                patch.object(router.subprocess, "run", side_effect=AssertionError("SSH must not start")):
            result = router.run_openwrt_router_audit()
        self.assertEqual(result["state"], "not_configured")
        self.assertFalse(result["network_used"])
        self.assertFalse(result["changes_made"])
        self.assertFalse(result["private_key_exposed"])

    def test_parser_rejects_unknown_and_unbounded_sections(self):
        valid = "\n".join([
            router.REMOTE_AUDIT_HEADER,
            "@@BEGIN:system_board@@",
            "{\"model\":\"netgear,r6080\"}",
            "@@END:system_board:0@@",
        ])
        parsed = router._parse_audit_output(valid)
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed[0]["system_board"], "{\"model\":\"netgear,r6080\"}")
        self.assertIsNone(router._parse_audit_output(valid.replace("system_board", "arbitrary")))
        self.assertIsNone(router._parse_audit_output("x" * (router.MAX_OUTPUT_CHARS + 1)))

    def test_connection_uses_only_pinned_fixed_ssh_command(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            identity = base / "persona_ed25519"
            identity.write_text("not-a-real-key", encoding="utf-8")
            known_hosts = base / "known_hosts"
            known_hosts.write_text("192.168.1.1 ssh-ed25519 ZmFrZQ==", encoding="utf-8")
            ssh = base / "ssh.exe"
            ssh.write_text("placeholder", encoding="utf-8")
            env = {
                "OPENWRT_SSH_ENABLED": "true",
                "OPENWRT_SSH_HOST": "192.168.1.1",
                "OPENWRT_SSH_PORT": "22",
                "OPENWRT_SSH_USER": "root",
                "OPENWRT_SSH_KEY_FILE": str(identity),
                "OPENWRT_SSH_KNOWN_HOSTS_FILE": str(known_hosts),
                "OPENWRT_SSH_EXECUTABLE": str(ssh),
            }
            stdout = "\n".join([
                router.REMOTE_AUDIT_HEADER,
                "@@BEGIN:system_board@@",
                "{}",
                "@@END:system_board:0@@",
            ])
            calls = []

            def fake_run(args, **kwargs):
                calls.append((args, kwargs))
                return subprocess.CompletedProcess(args, 0, stdout, "")

            with patch.dict(os.environ, env, clear=False), \
                    patch.object(router.subprocess, "run", side_effect=fake_run):
                result = router.run_openwrt_router_audit()

        self.assertEqual(result["state"], "ok")
        self.assertFalse(result["changes_made"])
        self.assertFalse(result["private_key_exposed"])
        args, kwargs = calls[0]
        self.assertEqual(args[-2:], ["root@192.168.1.1", router.REMOTE_AUDIT_COMMAND])
        self.assertIn("NUL", args)
        self.assertIn("StrictHostKeyChecking=yes", args)
        self.assertIn("PasswordAuthentication=no", args)
        self.assertIn("ClearAllForwardings=yes", args)
        self.assertFalse(kwargs["shell"])
        self.assertEqual(kwargs["stdin"], subprocess.DEVNULL)
        self.assertNotIn("CLOUD_API_KEY", kwargs["env"])


if __name__ == "__main__":
    unittest.main()