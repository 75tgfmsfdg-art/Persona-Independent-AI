# Persona cross-project handoff — phase 1 implementation plan

Date: 2026-11-30
Decision: Start with manual JSON packet import into Persona. Do not build a Codex runtime bridge or copy Codex/ChatGPT credentials.

## Phase 1 boundary

The import API accepts only a versioned handoff packet matching the project-neutral schema. It stores the packet in an owner-review state and displays its project IDs, title, objective, verified progress, proposed next actions, stop conditions, and source checksum. Import never starts work by itself.

The packet is untrusted data. `contains_secrets: false` is only an assertion; apply size limits, text screening, strict field/path validation, and project-ID validation against the approved project catalog. Reject unknown project IDs, absolute paths, traversal, arbitrary commands, embedded credentials, unsupported schema versions, and unexpected fields. Keep packet body and evidence references out of public/mobile summaries unless explicitly approved.

## Approval and execution boundary

- Authenticated owner must explicitly accept an imported packet into Persona's task queue.
- That acceptance means “queue this bounded task for review/processing”; it is not permission for OS, router, device, account, payment, upload, publication, or irreversible changes.
- Initial runnable actions map only to existing fixed read-only job types. Other action modes remain a draft/review state and cannot be run by the worker.
- No shell, arbitrary path, script, installer, credentials, or source text may be passed to a task executor.
- Each record needs a durable ID, packet SHA-256, project references, status, timestamps, owner decision, and audit event. Reject duplicate handoff IDs/checksums idempotently.
- Add cancellation and bounded retention before enabling automatic resumption. Never auto-resume a packet with unresolved owner decisions or untrusted evidence.

## UI and verification criteria

- Desktop UI has Import, Preview, Approve for bounded read-only processing, Reject, and Cancel controls with status/checkpoint display.
- Paired phone may view status and request owner approval; full packet content stays on authenticated local desktop unless a field is explicitly allowed for the paired-phone API.
- Prototype with a temporary SQLite database and harmless packet before touching the live database/service.
- Validate malformed, oversized, traversal, unknown project, duplicate, and credential-shaped inputs; verify imported tasks do not run before owner approval.
- Confirm existing fixed background jobs, cloud consent/budget rules, and local fallback remain unchanged.

## Dependencies and open work

1. Implement strict packet models and a validator against `CROSS_PROJECT_HANDOFF_SCHEMA.json` without adding a dependency unless necessary.
2. Add a separate handoff table/migration using a temporary database backup and integrity check.
3. Add owner-authenticated import/list/review/approve/reject/cancel APIs and a minimal desktop control.
4. Keep approval from executing actions outside the existing allowlist; connect only supported read-only jobs.
5. Create a temporary-DB prototype and complete focused validation before live service deployment.

Implementation status: deployed and verified on 2026-11-30. The 32 KiB packet validator, catalog/path/sensitive-content checks, owner-only import/review, fixed read-only action queueing, cancellation, terminal-record deletion, 200-record cap, desktop review controls, and paired-phone status/request controls are active. Six handoff-focused tests and the full 66-test suite passed. The live authenticated health and handoff endpoints returned 200, the live sessions database `quick_check` returned `ok`, and production contains no test handoffs. The pre-deployment online backup is retained and SHA-256 recorded in `TODO.md`. This does not enable a generic agent or grant Persona administrative credentials.
