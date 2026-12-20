# MCP SDK upstream review — 2026-12-20

## Finding

- Upstream release: [modelcontextprotocol/python-sdk v2.4.0](https://github.com/modelcontextprotocol/python-sdk/releases/tag/v2.4.0), published 2026-12-18 and presented by GitHub as a stable release.
- The repository currently pins `mcp==2.3.0`.
- The reviewed Persona use in `app/redmi_mcp.py` is a fixed, in-process MCP server with two owner-approved read-only tools. The model does not choose or invoke these device tools directly.
- A focused Python 3.15.2 in-process client/server smoke call with MCP 2.4.0 passed using a synthetic return value in place of the real device audit. This confirms basic SDK client/server dispatch only, not the host-tool checks or any phone interaction.

## Qualification status

MCP 2.4.0 is **not adopted** in the public dependency pin. The full Windows suite was run against a clean checkout with an isolated MCP 2.4.0 package overlay. For that candidate run, the local copy of `requirements.txt` and the dependency-status test fixture were temporarily changed to expect 2.4.0. The committed repository files were not changed. The run ended with 59 passed, 7 failed, 1 error, and 4 subtests passed in 119.75 seconds. The failures were in profile/session/diagnostics tests returning 503 or 401, and the error was a missing `ip_address` pytest fixture in `tests/test_phone_pairing_url.py`. The available run does not establish that these are MCP regressions or that they are unrelated to MCP. The suite must be diagnosed and made green before changing the supported pin.

The local source workspace contains unrelated pre-existing changes and was not used as a publication source. No production Persona package was changed or restarted.

## Release details reviewed

The upstream 2.4.0 notes include transport error types, stricter host/origin validation, bounded request handling, middleware/extensions, and a provisional Agent Skills extension. The existing Persona code does not enable the OAuth client, network transport, middleware/extensions, or provisional Skills extension. Those capabilities are not enabled by this review.

The SDK release metadata lists Python 3.11 or newer and the inspected project runtime is Python 3.15.2. The two wheels downloaded for this isolated test were SHA-256 checked against PyPI release metadata:

- `mcp-2.4.0-py3-none-any.whl`: `17eaeb940d1f8e379b9fd18af621f33cfcafc6928a17b28bfe51285c58565875`
- `mcp_types-2.4.0-py3-none-any.whl`: `d1506a9032d6f94fb3b7adaf00cd63315e7c73e7c19a43bbb1f22634daf48c7d`

## Next checks

1. Reproduce and fix the existing full-suite errors in a clean checkout.
2. Run the unmodified suite under both MCP 2.3.0 and 2.4.0 to compare behavior.
3. Keep the current 2.3.0 pin until the results are green and attributable.
4. Review the provisional Skills extension separately before any implementation.
