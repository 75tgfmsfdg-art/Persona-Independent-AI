from __future__ import annotations

import argparse
import base64
import ctypes
import hashlib
import json
import os
import platform
import sys
import time
import uuid
from ctypes import wintypes
from getpass import getpass
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import httpx
import psutil
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey


AGENT_VERSION = "0.1.0"
DPAPI_ENTROPY = b"IndependentAI.DeviceAgent.v1"
MAX_CONFIG_BYTES = 8192


class DataBlob(ctypes.Structure):
    _fields_ = [
        ("cbData", wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_ubyte)),
    ]


def _blob(data: bytes) -> tuple[DataBlob, ctypes.Array]:
    buffer = ctypes.create_string_buffer(data)
    return DataBlob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte))), buffer


def _dpapi(data: bytes, *, protect: bool) -> bytes:
    if os.name != "nt":
        raise RuntimeError("Device-agent keys can only be protected on Windows.")
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    source, source_buffer = _blob(data)
    entropy, entropy_buffer = _blob(DPAPI_ENTROPY)
    output = DataBlob()
    description = ctypes.c_wchar_p()
    ui_forbidden = 0x1
    if protect:
        function = crypt32.CryptProtectData
        function.argtypes = [
            ctypes.POINTER(DataBlob), wintypes.LPCWSTR, ctypes.POINTER(DataBlob),
            ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(DataBlob),
        ]
        function.restype = wintypes.BOOL
        success = function(
            ctypes.byref(source), "Independent AI device-agent key",
            ctypes.byref(entropy), None, None, ui_forbidden, ctypes.byref(output),
        )
    else:
        function = crypt32.CryptUnprotectData
        function.argtypes = [
            ctypes.POINTER(DataBlob), ctypes.POINTER(ctypes.c_wchar_p), ctypes.POINTER(DataBlob),
            ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(DataBlob),
        ]
        function.restype = wintypes.BOOL
        success = function(
            ctypes.byref(source), ctypes.byref(description),
            ctypes.byref(entropy), None, None, ui_forbidden, ctypes.byref(output),
        )
    if not success:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(output.pbData, output.cbData)
    finally:
        kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        kernel32.LocalFree.restype = ctypes.c_void_p
        kernel32.LocalFree(ctypes.cast(output.pbData, ctypes.c_void_p))
        if description:
            kernel32.LocalFree(ctypes.cast(description, ctypes.c_void_p))
        # Keep input buffers alive until the native call and cleanup finish.
        _ = source_buffer, entropy_buffer


def protect_private_key(private_key: bytes) -> bytes:
    return _dpapi(private_key, protect=True)


def unprotect_private_key(encrypted_key: bytes) -> bytes:
    return _dpapi(encrypted_key, protect=False)


def normalize_server_url(value: str) -> str:
    parsed = urlsplit(value.strip())
    local_http = parsed.scheme == "http" and parsed.hostname in {"127.0.0.1", "::1", "localhost"}
    if (parsed.scheme != "https" and not local_http) or not parsed.hostname:
        raise ValueError("The control-plane URL must use HTTPS.")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("The control-plane URL cannot contain credentials, a query, or a fragment.")
    if parsed.path not in ("", "/"):
        raise ValueError("Use the control-plane origin only, without an API path.")
    return urlunsplit((parsed.scheme, parsed.netloc, "", "", "")).rstrip("/")


def default_config_path() -> Path:
    local_app_data = os.environ.get("LOCALAPPDATA")
    if not local_app_data:
        raise RuntimeError("LOCALAPPDATA is unavailable; run this on a signed-in Windows account.")
    return Path(local_app_data) / "IndependentAI" / "device-agent.json"


def _verify_option(ca_bundle: str | None):
    if not ca_bundle:
        return True
    path = Path(ca_bundle).expanduser().resolve()
    if not path.is_file():
        raise ValueError("The specified CA bundle file does not exist.")
    return str(path)


def _write_config(path: Path, config: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(config, indent=2), encoding="utf-8")
    os.replace(temporary, path)


def pair(server_url: str, device_name: str, ca_bundle: str | None, config_path: Path) -> None:
    server = normalize_server_url(server_url)
    verify = _verify_option(ca_bundle)
    if config_path.exists():
        raise ValueError(f"Agent config already exists at {config_path}; remove it only after revoking the old identity.")
    name = device_name.strip()
    if not name or len(name) > 80:
        raise ValueError("Choose a device name between 1 and 80 characters.")
    code = getpass("Enter the one-time agent pairing code: ").strip()
    if not 8 <= len(code) <= 64:
        raise ValueError("The pairing code length is invalid.")

    private_key = Ed25519PrivateKey.generate()
    public_key_hex = private_key.public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw
    ).hex()
    private_bytes = private_key.private_bytes(
        serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption()
    )
    protected_private_key = base64.b64encode(protect_private_key(private_bytes)).decode("ascii")
    payload = {"code": code, "device_name": name, "public_key_hex": public_key_hex}
    try:
        with httpx.Client(verify=verify, trust_env=False, timeout=10.0) as client:
            response = client.post(f"{server}/api/agents/pair", json=payload)
            response.raise_for_status()
            paired = response.json()
    except httpx.HTTPError as exc:
        raise RuntimeError("Could not pair with the control plane. Check its HTTPS address, certificate, and one-time code.") from exc
    agent_id = paired.get("agent_id")
    if not isinstance(agent_id, str) or not agent_id:
        raise RuntimeError("The control plane returned an invalid pairing response.")
    config = {
        "agent_id": agent_id,
        "device_name": name,
        "server_url": server,
        "ca_bundle": verify if isinstance(verify, str) else None,
        "private_key_dpapi": protected_private_key,
        "agent_version": AGENT_VERSION,
    }
    _write_config(config_path, config)
    print(f"Paired {name}. The private key is protected for this Windows user.")


def build_health_report() -> dict:
    memory = psutil.virtual_memory()
    disk = psutil.disk_usage(str(Path.home()))
    try:
        with httpx.Client(trust_env=False, timeout=1.5) as client:
            response = client.get("http://127.0.0.1:8000/api/health")
        service_status = "ok" if response.status_code in (200, 401) else "degraded"
    except httpx.HTTPError:
        service_status = "offline"
    return {
        "os_name": platform.system(),
        "os_build": platform.version(),
        "architecture": platform.machine(),
        "agent_version": AGENT_VERSION,
        "service_status": service_status,
        "memory_total_mb": int(memory.total / (1024**2)),
        "memory_available_mb": int(memory.available / (1024**2)),
        "disk_total_mb": int(disk.total / (1024**2)),
        "disk_free_mb": int(disk.free / (1024**2)),
    }


def signature_message(method: str, path: str, body: bytes, timestamp: str,
                      nonce: str, agent_id: str) -> bytes:
    body_hash = hashlib.sha256(body).hexdigest()
    canonical = "\n".join((method.upper(), path, body_hash, timestamp, nonce, agent_id))
    return canonical.encode("utf-8")


def load_config(path: Path) -> dict:
    if not path.is_file():
        raise ValueError(f"Agent config was not found at {path}; pair this device first.")
    if path.stat().st_size > MAX_CONFIG_BYTES:
        raise ValueError("Agent config is unexpectedly large.")
    config = json.loads(path.read_text(encoding="utf-8"))
    config["server_url"] = normalize_server_url(config["server_url"])
    config["verify"] = _verify_option(config.get("ca_bundle"))
    return config


def heartbeat(config_path: Path, *, dry_run: bool = False) -> None:
    report = build_health_report()
    if dry_run:
        print(json.dumps(report, indent=2))
        return
    config = load_config(config_path)
    try:
        encrypted = base64.b64decode(config["private_key_dpapi"], validate=True)
        private_bytes = unprotect_private_key(encrypted)
        private_key = Ed25519PrivateKey.from_private_bytes(private_bytes)
    except (KeyError, ValueError, TypeError) as exc:
        raise RuntimeError("Could not unlock this device's private key.") from exc
    body = json.dumps(report, separators=(",", ":"), sort_keys=True).encode("utf-8")
    timestamp = str(int(time.time()))
    nonce = uuid.uuid4().hex
    path = f"/api/agents/{config['agent_id']}/heartbeat"
    signature = private_key.sign(
        signature_message("POST", path, body, timestamp, nonce, config["agent_id"])
    ).hex()
    headers = {
        "Content-Type": "application/json",
        "X-Agent-Timestamp": timestamp,
        "X-Agent-Nonce": nonce,
        "X-Agent-Signature": signature,
    }
    try:
        with httpx.Client(verify=config["verify"], trust_env=False, timeout=10.0) as client:
            response = client.post(config["server_url"] + path, content=body, headers=headers)
            response.raise_for_status()
    except httpx.HTTPError as exc:
        raise RuntimeError("The signed health check-in failed. Confirm the control-plane address and network connection.") from exc
    print("Read-only health report accepted.")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Independent AI read-only device health agent")
    commands = parser.add_subparsers(dest="command", required=True)
    pair_parser = commands.add_parser("pair", help="enroll this Windows computer")
    pair_parser.add_argument("--server-url", required=True, help="HTTPS control-plane origin")
    pair_parser.add_argument("--device-name", required=True, help="owner-chosen device label")
    pair_parser.add_argument("--ca-bundle", help="PEM CA bundle used to verify the control-plane certificate")
    pair_parser.add_argument("--config", type=Path, default=None, help="optional agent config path")
    heartbeat_parser = commands.add_parser("heartbeat", help="send one signed, read-only health report")
    heartbeat_parser.add_argument("--config", type=Path, default=None, help="optional agent config path")
    heartbeat_parser.add_argument("--dry-run", action="store_true", help="show the health fields without sending them")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        config_path = args.config or default_config_path()
        if args.command == "pair":
            pair(args.server_url, args.device_name, args.ca_bundle, config_path)
        elif args.command == "heartbeat":
            heartbeat(config_path, dry_run=args.dry_run)
        return 0
    except (ValueError, OSError, RuntimeError, json.JSONDecodeError) as exc:
        print(f"Agent operation failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
