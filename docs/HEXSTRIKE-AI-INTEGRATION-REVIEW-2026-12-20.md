# HexStrike AI integration review — 2026-12-20

## Source and license

- Project: [0x4m4/hexstrike-ai](https://github.com/0x4m4/hexstrike-ai)
- Inspected commit: `d689933ff579d839c676c82b231f8e98326c5f04`, dated 2026-08-03.
- Upstream license: MIT.
- Two Python files parsed successfully with the standard-library AST parser. Static analysis found 151 MCP tool decorators, 156 Flask routes, and two `shell=True` call sites in the server file. No source module was executed.

## Decision

Do not register the upstream MCP server with Persona or Codex and do not start the HTTP server on the host or LAN. The tool surface includes arbitrary shell command execution, Python code execution and package installation, file create/modify/delete, process management, network scans, exploitation and password-cracking tools. The Flask server binds to `0.0.0.0`. The inspected command, file, Python execution, and process endpoints showed no authentication check or target allowlist. The MCP client uses plain HTTP to its backend by default.

The README's optional client-side `alwaysAllow` setting is not a server authentication boundary. A private local port alone would still leave an unrestricted command and code-execution service available to local processes, so it is not accepted as the production integration.

## Dependencies and install status

The upstream requirements include older or broad ranges such as `psutil<6`, `fastmcp<1`, and `mitmproxy<11`, plus `angr` and `pwntools`. The listed external security tools require separate installs. A full dependency installation and any tool installation were not run. This avoids changing shared Python environments and avoids installing dozens of tools that are not needed by current projects.

## Reuse path

The source is useful as a catalog of security-tool integrations and architecture references. If a future lab-specific adaptation is built, it should be a separate minimal adapter with authenticated local transport, a hard target allowlist, bounded read-only scan profiles, no generic command/code execution, and explicit approval before each active test. Exclude password-cracking, exploitation, payload generation, credential-harvesting, file-write/delete, and process-control tools. Test it with synthetic targets in isolation before any device or LAN use.

For now, Persona's integration is limited to this reviewed knowledge record. No new runtime tool capability is enabled.
