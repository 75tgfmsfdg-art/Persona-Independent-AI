"""Start the API using the project's localhost or HTTPS LAN settings."""

from __future__ import annotations

import ipaddress
import os
from pathlib import Path

import uvicorn
from dotenv import load_dotenv


ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env")

host = os.getenv("AI_BIND_HOST", "127.0.0.1").strip()
port = int(os.getenv("AI_PORT", "8000"))
cert_value = os.getenv("AI_TLS_CERT_FILE", "").strip()
key_value = os.getenv("AI_TLS_KEY_FILE", "").strip()

try:
    is_loopback = ipaddress.ip_address(host).is_loopback
except ValueError:
    is_loopback = host.lower() == "localhost"

if not is_loopback and (not cert_value or not key_value):
    raise SystemExit("Refusing a network bind without both AI_TLS_CERT_FILE and AI_TLS_KEY_FILE.")

cert = (ROOT / cert_value).resolve() if cert_value and not Path(cert_value).is_absolute() else Path(cert_value)
key = (ROOT / key_value).resolve() if key_value and not Path(key_value).is_absolute() else Path(key_value)
if bool(cert_value) != bool(key_value):
    raise SystemExit("Configure both AI_TLS_CERT_FILE and AI_TLS_KEY_FILE, or leave both blank.")
if cert_value and (not cert.is_file() or not key.is_file()):
    raise SystemExit("HTTPS certificate files are missing. Check the AI_TLS_CERT_FILE and AI_TLS_KEY_FILE settings.")

scheme = "https" if cert_value else "http"
print(f"Independent AI listening on {scheme}://{host}:{port}", flush=True)
uvicorn.run(
    "app.main:app",
    host=host,
    port=port,
    ssl_certfile=str(cert) if cert_value else None,
    ssl_keyfile=str(key) if key_value else None,
)
