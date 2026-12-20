# MCP SDK upstream review — 2026-12-20

## Finding

- Upstream release: [modelcontextprotocol/python-sdk v2.4.0](https://github.com/modelcontextprotocol/python-sdk/releases/tag/v2.4.0), published 2026-12-18 and presented by GitHub as a stable release.
- Persona uses an in-process MCP server in `app/redmi_mcp.py` for two fixed, owner-approved read-only tools.
- The release is compatible with the checked Python 3.15.2 environment. The dependency was updated to `mcp==2.4.0`, with its resolver-selected `mcp-types==2.4.0`.

## Validation

- Both wheels were downloaded and SHA-256 matched the digests returned by PyPI release metadata.
  - `mcp-2.4.0-py3-none-any.whl`: `17eaeb940d1f8e379b9fd18af621f33cfcafc6928a17b28bfe51285c58565875`
  - `mcp_types-2.4.0-py3-none-any.whl`: `d1506a9032d6f94fb3b7adaf00cd63315e7c73e7c19a43bbb1f22634daf48c7d`
- A focused in-process client/server smoke call passed with a synthetic return value in place of the real device audit. This checks SDK dispatch only and does not contact a phone.
- The full suite passed in a clean checkout on Windows with Python 3.15.2, an isolated MCP 2.4.0 package overlay, and the documented test-only `AI_API_TOKEN`: **66 passed, 4 subtests passed in 111.30 seconds**. The local test fixture was updated to expect the new pin.
- The suite exposed a pytest collection defect. A certificate helper named `test_certificate` was being collected as a pytest test and requesting a nonexistent fixture. It was renamed `make_test_certificate`, after which the full suite passed.
- The initial run omitted the documented test-only API token and had the helper-collection issue. It produced failures and was superseded by the passing rerun above.

No production Persona package was changed or restarted. Linux/macOS and clean-install platform validation remain open.

## Release details and boundaries

The upstream 2.4.0 notes include transport error types, stricter host/origin validation, bounded request handling, middleware/extensions, and a provisional Agent Skills extension. Persona does not enable the OAuth client, network transport, middleware/extensions, or provisional Skills extension as part of this update.

Keep the existing fixed tool allowlist and read-only device boundaries. Review the provisional Skills API separately before using it.
