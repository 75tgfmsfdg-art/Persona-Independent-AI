"""Owner-approved, read-only Redmi project tools exposed through MCP.

The model does not call these tools. The desktop owner starts a background job,
which invokes the fixed MCP tool selected by application code.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
from functools import cache
from pathlib import Path
from typing import Any

_PS_SIGNATURE_CHECK = r'''
$root = Join-Path $env:LOCALAPPDATA 'Android\Sdk\platform-tools'
$names = @('adb.exe', 'fastboot.exe')
$result = foreach ($name in $names) {
  $path = Join-Path $root $name
  if (-not (Test-Path -LiteralPath $path -PathType Leaf)) {
    [pscustomobject]@{ name=$name; exists=$false; valid=$false; signer='' }
    continue
  }
  $signature = Get-AuthenticodeSignature -LiteralPath $path
  $signer = ''
  if ($signature.SignerCertificate) { $signer = $signature.SignerCertificate.Subject }
  [pscustomobject]@{
    name=$name
    exists=$true
    valid=($signature.Status -eq 'Valid' -and $signer -match 'Google LLC')
    signer=$signer
  }
}
ConvertTo-Json -InputObject @($result) -Compress
'''


def _powershell(command: str, timeout: float = 15) -> subprocess.CompletedProcess[str]:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    # Codex can launch this app from PowerShell 7 while advertising PowerShell 7
    # module paths to child Windows PowerShell 5.1 processes. Keep the child on
    # its own inbox module path so Authenticode verification loads reliably.
    env = os.environ.copy()
    windows = env.get("WINDIR", r"C:\Windows")
    env["PSModulePath"] = os.pathsep.join((
        str(Path(windows) / "System32" / "WindowsPowerShell" / "v1.0" / "Modules"),
        r"C:\Program Files\WindowsPowerShell\Modules",
    ))
    return subprocess.run(
        ["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", command],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
        creationflags=flags,
        env=env,
    )


def _tool_paths() -> dict[str, Path]:
    local = os.environ.get("LOCALAPPDATA")
    if not local:
        raise RuntimeError("The Windows user profile location is unavailable.")
    root = Path(local) / "Android" / "Sdk" / "platform-tools"
    return {name: root / name for name in ("adb.exe", "fastboot.exe")}


def _verified_tools() -> tuple[dict[str, Path], dict[str, Any]]:
    paths = _tool_paths()
    check = _powershell(_PS_SIGNATURE_CHECK)
    if check.returncode != 0:
        raise RuntimeError("Windows could not verify the Android Platform-Tools signatures.")
    try:
        rows = json.loads(check.stdout)
    except (json.JSONDecodeError, TypeError) as exc:
        raise RuntimeError("Windows returned an unreadable Platform-Tools signature result.") from exc
    if isinstance(rows, dict):
        rows = [rows]
    by_name = {row.get("name"): row for row in rows if isinstance(row, dict)}
    for name in ("adb.exe", "fastboot.exe"):
        row = by_name.get(name) or {}
        if not row.get("exists") or not row.get("valid"):
            raise RuntimeError(f"Stopped: {name} is missing or does not have a valid Google LLC signature.")
    return paths, by_name


def _run_version(path: Path, args: list[str], timeout: float = 10) -> str:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    result = subprocess.run(
        [str(path), *args], capture_output=True, text=True, timeout=timeout,
        check=False, creationflags=flags,
    )
    return "\n".join(part.strip() for part in (result.stdout, result.stderr) if part.strip())[:1000]


def _platform_tools_status() -> dict[str, Any]:
    paths, signatures = _verified_tools()
    return {
        "state": "ready",
        "directory": "%LOCALAPPDATA%\\Android\\Sdk\\platform-tools",
        "tools": {
            "adb": {
                "version": _run_version(paths["adb.exe"], ["version"]),
                "signer": signatures["adb.exe"].get("signer", ""),
            },
            "fastboot": {
                "version": _run_version(paths["fastboot.exe"], ["--version"]),
                "signer": signatures["fastboot.exe"].get("signer", ""),
            },
        },
    }


def _fastboot_audit() -> dict[str, Any]:
    paths, _ = _verified_tools()
    fastboot = paths["fastboot.exe"]
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    listing = subprocess.run(
        [str(fastboot), "devices"], capture_output=True, text=True, timeout=12,
        check=False, creationflags=flags,
    )
    devices = []
    for line in f"{listing.stdout}\n{listing.stderr}".splitlines():
        match = re.match(r"^\s*(\S+)\s+fastboot\b", line, re.IGNORECASE)
        if match:
            devices.append(match.group(1))
    if len(devices) == 0:
        return {"state": "no_fastboot_device", "queries_sent": False,
                "message": "No Fastboot device was detected. No device queries were sent."}
    if len(devices) != 1:
        return {"state": "multiple_fastboot_devices", "device_count": len(devices),
                "queries_sent": False,
                "message": "Multiple Fastboot devices were detected. Disconnect extras; no device queries were sent."}

    serial = devices[0]
    values: dict[str, dict[str, Any]] = {}
    for key in ("product", "unlocked", "secure", "current-slot", "slot-count", "version-bootloader"):
        try:
            result = subprocess.run(
                [str(fastboot), "-s", serial, "getvar", key],
                capture_output=True, text=True, timeout=12, check=False,
                creationflags=flags,
            )
            raw = "\n".join(part for part in (result.stdout, result.stderr) if part).replace(serial, "[redacted]")
            values[key] = {"output": raw.strip()[:1200], "exit_code": result.returncode}
        except subprocess.TimeoutExpired:
            values[key] = {"output": "Timed out; stopped this read-only query.", "exit_code": None}

    return {
        "state": "one_fastboot_device_queried",
        "device_count": 1,
        "serial_logged": False,
        "values": values,
        "message": "Read-only Fastboot properties collected. No unlock, flash, erase, reboot, or slot-change command was run.",
    }


def platform_tools_status() -> str:
    """Check the installed Google-signed ADB and Fastboot versions without contacting a phone."""
    return json.dumps(_platform_tools_status(), ensure_ascii=False)


def redmi_fastboot_read_only_audit() -> str:
    """Read a fixed allowlist of Fastboot properties from exactly one connected device; never changes device state."""
    return json.dumps(_fastboot_audit(), ensure_ascii=False)


@cache
def _get_mcp_server():
    from mcp.server import MCPServer

    server = MCPServer("Persona Redmi Read-Only Tools")
    server.tool()(platform_tools_status)
    server.tool()(redmi_fastboot_read_only_audit)
    return server


async def call_mcp_tool(name: str) -> dict[str, Any]:
    if name not in {"platform_tools_status", "redmi_fastboot_read_only_audit"}:
        raise ValueError("This MCP tool is not allowlisted.")
    from mcp import Client

    async with Client(_get_mcp_server()) as client:
        result = await client.call_tool(name, {})
    if result.is_error:
        raise RuntimeError("The read-only MCP tool reported an error.")
    texts = [getattr(block, "text", "") for block in result.content]
    try:
        return json.loads("\n".join(text for text in texts if text))
    except (json.JSONDecodeError, TypeError) as exc:
        raise RuntimeError("The read-only MCP tool returned an invalid result.") from exc
