from __future__ import annotations

import ipaddress
import os
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


OPENWRT_ROUTER_AUDIT_JOB = "r6080_read_only_audit"
REMOTE_AUDIT_COMMAND = "persona-r6080-audit-v1"
REMOTE_AUDIT_HEADER = "PERSONA_R6080_AUDIT_V1"
MAX_OUTPUT_CHARS = 32_000
ALLOWED_SECTIONS = frozenset({
    "system_board", "system_info", "overlay", "ip_rules", "route_main", "route_100",
    "firestick_248", "lr_left_217", "wireguard_status", "wireguard_handshakes",
    "wireguard_transfer", "firestick_firewall", "lr_left_firewall", "package_upgrades",
})


def _not_ready(state: str, message: str) -> dict[str, Any]:
    return {
        "state": state,
        "message": message,
        "network_used": False,
        "changes_made": False,
        "private_key_exposed": False,
    }


def _configuration() -> dict[str, Any] | dict[str, str]:
    if os.getenv("OPENWRT_SSH_ENABLED", "false").strip().lower() not in {"1", "true", "yes"}:
        return {"state": "not_configured", "message": "Router access is disabled until the owner installs the restricted SSH key."}
    host = os.getenv("OPENWRT_SSH_HOST", "").strip()
    if not host:
        return {"state": "not_configured", "message": "Set OPENWRT_SSH_HOST to the router's private IPv4 address to enable the read-only audit."}
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return {"state": "invalid_configuration", "message": "Router address must be a private IP address."}
    if address.version != 4 or not address.is_private or address.is_loopback or address.is_unspecified:
        return {"state": "invalid_configuration", "message": "Router access is limited to a private IPv4 address."}
    try:
        port = int(os.getenv("OPENWRT_SSH_PORT", "22"))
    except ValueError:
        return {"state": "invalid_configuration", "message": "Router SSH port is invalid."}
    if not 1 <= port <= 65535:
        return {"state": "invalid_configuration", "message": "Router SSH port is invalid."}
    username = os.getenv("OPENWRT_SSH_USER", "root").strip()
    if username != "root":
        return {"state": "invalid_configuration", "message": "This fixed router profile requires the existing OpenWrt root account."}
    identity = Path(os.getenv("OPENWRT_SSH_KEY_FILE", ""))
    known_hosts = Path(os.getenv("OPENWRT_SSH_KNOWN_HOSTS_FILE", ""))
    if not identity.is_absolute() or identity.suffix == ".pub" or not identity.is_file():
        return {"state": "not_configured", "message": "The dedicated private key file is not available."}
    if not known_hosts.is_absolute() or not known_hosts.is_file():
        return {"state": "not_configured", "message": "The dedicated pinned router host-key file is not available."}
    ssh = os.getenv("OPENWRT_SSH_EXECUTABLE", "").strip()
    ssh_path = Path(ssh) if ssh else None
    if ssh_path and ssh_path.is_file():
        executable = str(ssh_path)
    else:
        executable = shutil.which("ssh.exe") or shutil.which("ssh") or ""
        if not executable:
            default_ssh = Path(os.getenv("SystemRoot", r"C:\Windows")) / "System32" / "OpenSSH" / "ssh.exe"
            executable = str(default_ssh) if default_ssh.is_file() else ""
    if not executable:
        return {"state": "not_configured", "message": "Windows OpenSSH client was not found."}
    try:
        timeout = float(os.getenv("OPENWRT_SSH_TIMEOUT_SECONDS", "18"))
    except ValueError:
        timeout = 18.0
    timeout = min(max(timeout, 5.0), 30.0)
    return {
        "host": host, "port": port, "username": username,
        "identity": identity, "known_hosts": known_hosts,
        "executable": executable, "timeout": timeout,
    }


def _parse_audit_output(stdout: str) -> tuple[dict[str, str], dict[str, int]] | None:
    if len(stdout) > MAX_OUTPUT_CHARS:
        return None
    lines = stdout.splitlines()
    if not lines or lines[0].strip() != REMOTE_AUDIT_HEADER:
        return None
    sections: dict[str, str] = {}
    exit_codes: dict[str, int] = {}
    current: str | None = None
    content: list[str] = []
    for line in lines[1:]:
        if line.startswith("@@BEGIN:") and line.endswith("@@"):
            if current is not None:
                return None
            name = line[len("@@BEGIN:"):-2]
            if name not in ALLOWED_SECTIONS or name in sections:
                return None
            current = name
            content = []
            continue
        if line.startswith("@@END:") and line.endswith("@@"):
            if current is None:
                return None
            fields = line[len("@@END:"):-2].rsplit(":", 1)
            if len(fields) != 2 or fields[0] != current or not fields[1].isdigit():
                return None
            sections[current] = "\n".join(content).strip()[:4_000]
            exit_codes[current] = int(fields[1])
            current = None
            content = []
            continue
        if current is None:
            if line.strip():
                return None
        else:
            content.append(line[:1_000])
    if current is not None or not sections:
        return None
    return sections, exit_codes


def _error_state(stderr: str) -> tuple[str, str]:
    lowered = stderr.lower()
    if "host key verification failed" in lowered or "remote host identification has changed" in lowered:
        return "host_key_rejected", "Router host key did not match the pinned identity; no connection was trusted."
    if "permission denied" in lowered or "no supported authentication methods" in lowered:
        return "key_not_installed", "The router did not accept Persona's restricted public key."
    if "request denied" in lowered:
        return "remote_command_denied", "The router's fixed audit gateway denied the request."
    return "connection_failed", "The authenticated router audit did not complete."


def run_openwrt_router_audit() -> dict[str, Any]:
    """Run one fixed, read-only audit through a pinned SSH identity and remote forced command."""
    config = _configuration()
    if "state" in config:
        return _not_ready(str(config["state"]), str(config["message"]))
    args = [
        config["executable"], "-F", "NUL", "-T", "-n", "-i", str(config["identity"]),
        "-p", str(config["port"]),
        "-o", "BatchMode=yes",
        "-o", "IdentitiesOnly=yes",
        "-o", "IdentityAgent=none",
        "-o", "PreferredAuthentications=publickey",
        "-o", "PubkeyAuthentication=yes",
        "-o", "PasswordAuthentication=no",
        "-o", "KbdInteractiveAuthentication=no",
        "-o", "StrictHostKeyChecking=yes",
        "-o", f"UserKnownHostsFile={config['known_hosts']}",
        "-o", "GlobalKnownHostsFile=NUL",
        "-o", "UpdateHostKeys=no",
        "-o", "ClearAllForwardings=yes",
        "-o", "ForwardAgent=no",
        "-o", "RequestTTY=no",
        "-o", "ControlMaster=no",
        "-o", "ProxyCommand=none",
        "-o", "PermitLocalCommand=no",
        "-o", "ConnectTimeout=5",
        "-o", "ServerAliveInterval=3",
        "-o", "ServerAliveCountMax=1",
        f"{config['username']}@{config['host']}",
        REMOTE_AUDIT_COMMAND,
    ]
    inherited = os.environ
    child_env = {
        name: inherited[name]
        for name in ("PATH", "SystemRoot", "WINDIR", "TEMP", "TMP", "USERPROFILE", "HOMEDRIVE", "HOMEPATH")
        if inherited.get(name)
    }
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        completed = subprocess.run(
            args, stdin=subprocess.DEVNULL, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=config["timeout"],
            check=False, shell=False, env=child_env, creationflags=flags,
        )
    except subprocess.TimeoutExpired:
        return {
            "state": "timeout", "message": "Router did not finish the fixed audit before its time limit.",
            "network_used": True, "changes_made": False, "private_key_exposed": False,
        }
    except OSError:
        return {
            "state": "connection_failed", "message": "Windows OpenSSH could not start the router connection.",
            "network_used": False, "changes_made": False, "private_key_exposed": False,
        }
    if completed.returncode != 0:
        state, message = _error_state(completed.stderr[:2_000])
        return {
            "state": state, "message": message,
            "network_used": True, "changes_made": False, "private_key_exposed": False,
        }
    parsed = _parse_audit_output(completed.stdout)
    if parsed is None:
        return {
            "state": "invalid_output", "message": "Router output did not match the fixed audit format.",
            "network_used": True, "changes_made": False, "private_key_exposed": False,
        }
    sections, exit_codes = parsed
    return {
        "state": "ok" if all(code == 0 for code in exit_codes.values()) else "partial",
        "captured_at": datetime.now(timezone.utc).isoformat(),
        "sections": sections,
        "section_exit_codes": exit_codes,
        "network_used": True,
        "changes_made": False,
        "private_key_exposed": False,
        "arbitrary_command_enabled": False,
    }
