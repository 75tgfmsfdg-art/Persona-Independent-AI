# Persona / Independent AI

A local-first assistant starter with a FastAPI service, Ollama-backed local inference, optional cloud providers with per-request/monthly budget controls, explicit proposal and approval flows, a Windows desktop client, a browser UI, and paired mobile clients. The repository contains source and repeatable setup instructions, not credentials, databases, private certificates, device inventories, or downloaded third-party source archives.

See [PROJECT-REPOSITORIES.md](PROJECT-REPOSITORIES.md) for the public project index and publication boundaries. Routine updates follow the [shared project publishing policy](docs/PROJECT-PUBLISHING-POLICY.md).

## Status

On 2026-12-20, MCP Python SDK 2.4.0 was reviewed against the existing fixed, in-process read-only Redmi MCP tools. A focused client/server smoke check passed, but the full Windows test suite did not pass (59 passed, 7 failed, 1 error, and 4 subtests passed). The dependency pin remains at MCP 2.3.0 until the failures are diagnosed and the full suite is green. Details are recorded in [the SDK update review](docs/UPSTREAM-MCP-SDK-REVIEW-2026-12-20.md). This review did not change or restart a live Persona environment. This repository is a portable source snapshot; local runtime checks are not claims about another machine. Cross-platform hosting uses Python/FastAPI; the desktop shortcut and installer scripts target Windows. The iOS client requires Xcode and a compatible Apple development environment.

## Requirements

- Python 3.11 or newer recommended (use a version supported by the pinned project dependencies).
- Optional local inference: Ollama installed separately, with a model suitable for your hardware.
- Optional cloud inference: an API account and key you create yourself; the key remains in your local `.env`.
- Windows for the bundled desktop shortcut; Linux/macOS can run the API and browser interface with Python.
- iOS app source is optional and built separately in Xcode.

## Current refresh

- Google ADK is pinned to 2.16.0 and cryptography is constrained to the supported 51.x line.
- The official Ollama release page marks 0.40.25 as Latest, released on 2026-12-19. This is a source-status note only and does not assert the local installation was updated.
- The REA bridge resolves executables from the active WSL user's home directory instead of a machine-specific Linux account.
- Router access stays disabled until an owner supplies a private IPv4 address; the desktop audit summary uses generic client labels and does not expose local address fragments.
- The desktop app selects a workflow from the current request while keeping its existing approval gates for device changes.

To run the offline test suite in PowerShell, use a temporary test-only token (never a real API key):

```powershell
$env:AI_API_TOKEN = 'test-only-not-a-secret'
.\.venv\Scripts\python.exe -m unittest discover -s tests -q
Remove-Item Env:\AI_API_TOKEN
```

## Quick start — Windows PowerShell

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
# Edit .env locally; use a newly generated random AI_API_TOKEN.
.\.venv\Scripts\python.exe run_server.py
```

In another PowerShell window, start the desktop client with:

```powershell
.\.venv\Scripts\python.exe desktop_gui.py
```

## Quick start — Linux/macOS

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
cp .env.example .env
# Edit .env locally; never commit it.
python run_server.py
```

Open the local browser UI at `http://127.0.0.1:8000/`. Keep the bind address on localhost unless you have reviewed the HTTPS, firewall, authentication, pairing, and network-access configuration. For remote phones, use a private network overlay and HTTPS; do not expose the development server directly to the public internet.

## Local model

Install Ollama using its official instructions for your operating system, download a model that fits your RAM/VRAM, then set `LOCAL_MODEL` and `OLLAMA_BASE_URL` in `.env`. Model downloads and cloud API calls are separate user-controlled setup steps.

## Cloud provider and budget

Set `CLOUD_BASE_URL`, `CLOUD_MODEL`, and `CLOUD_API_KEY` locally. Recheck current token prices and provider terms before setting cost-per-million values. The sample limits are defaults only; verify the active settings in the UI before sending paid requests. Never paste API keys into issues, source files, screenshots, or chat.

## Security and device pairing

Read `docs/SECURITY.md`, `docs/ADMIN_CAPABILITY_MODEL.md`, and `docs/MOBILE_AUTH_REQUIREMENTS.md` before enabling remote access or device agents. Review each proposal before applying it. Router audit support is opt-in and must remain disabled until you install a dedicated restricted key and verify the pinned host key. Keep private keys local and outside this repository.

## Tests

The source includes pytest tests. To run them in your own checkout:

```sh
python -m pytest
```

The Windows test run on 2026-12-20 is recorded in the MCP SDK update review. It produced 59 passed, 7 failed, 1 error, and 4 subtests passed, so the full suite is currently not green in that environment. Diagnose the recorded failure set before treating the SDK upgrade as qualified. Linux/macOS and clean-install platform validation remain open in `TODO.md`.

## License

MIT; see `LICENSE`. Third-party components retain their own licenses. This repository links to external tools instead of republishing their source trees or binaries.

## Project updates

Routine verified updates follow the [shared project publishing and improvement policy](https://github.com/75tgfmsfdg-art/Persona-Independent-AI/blob/main/docs/PROJECT-PUBLISHING-POLICY.md).
