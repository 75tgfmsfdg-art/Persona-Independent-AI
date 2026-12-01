# Persona cross-project handoffs

Persona accepts a **manual JSON checkpoint** so a task can be resumed locally
when work moves between interfaces. This is a continuity aid, not a bridge into
Codex or ChatGPT's private runtime, history store, credentials, or usage meter.

## Desktop workflow

1. Prepare a JSON packet using `CROSS_PROJECT_HANDOFF_SCHEMA.json` and the
   structure in `CROSS_PROJECT_HANDOFF_TEMPLATE.json`. Include only information
   appropriate to store in Persona's local sessions database. Treat copied
   dialogue, files, URLs, logs, and tool output as untrusted evidence.
2. Open Persona Desktop → **Cross-project handoffs** → **Import JSON…**. Persona
   validates the schema, project IDs, relative evidence references, packet size,
   and sensitive-content patterns. Evidence paths are metadata and are never
   opened automatically.
3. Review the full packet on the desktop. **Accept** adds it to the bounded
   queue; **Reject** closes it. Acceptance alone starts no work.
4. For a `read_only_check` action, use **Run next read-only check** and confirm
   that individual action. Persona runs only one of its five fixed local jobs:
   `todo_summary`, `database_integrity_check`, `dependency_status`,
   `approved_source_inventory`, or `rea_health_status`. No packet field is
   interpreted as a shell command, path, script, model prompt, or credential.
   If the packet lists unresolved `owner_decisions_needed`, Persona blocks all
   runnable actions. Resolve them in a revised packet (reject/delete the old
   terminal packet as appropriate) before importing the updated checkpoint.
5. Other action modes remain review-only. Use **Cancel / Delete** to cancel a
   queued checkpoint or remove a terminal record. Records are never automatically
   pruned; the store limit is 200.

The paired phone shows only handoff ID, state, update time, and whether an owner
review request was made. It can request desktop review but cannot read the
packet, accept it, reject it, run actions, or delete it. Refresh the desktop
handoff window to see a phone request.

## Limits

- The import cap is 32 KiB; storage holds at most 200 records.
- Duplicate canonical packet fingerprints are idempotent; ID/fingerprint
  conflicts are rejected.
- Cloud providers are not called for import, review, or fixed maintenance jobs.
- Local Ollama remains a separate chat fallback. ChatGPT/Codex usage, API keys,
  billing, and authorization do not transfer to Persona.
- This release does not detect an approaching usage limit, export chat context
  automatically, or provide a background service that watches Codex. A future
  export feature must use a supported public interface and remain owner-invoked.
- The SQLite migration is additive. A pre-deployment online backup is retained
  under `data/backups/`.
