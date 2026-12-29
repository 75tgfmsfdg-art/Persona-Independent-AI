# R5 restricted mobile review

This directory contains a standalone review prototype, not a change to the production app or a deployed server. It is intentionally not imported by the existing application.

- `review_body_contract.py`: exact route/body contract; rejects cloud enablement, system overrides, duplicate JSON keys and owner/admin routes. The role parameter **must come from independently authenticated backend state**, never client input.
- `mobile_review.js` and `mobile_review.html`: restricted local-only pairing, health, sessions and chat interface, no browser persistent token storage or external assets. The page contains a CSP hash for its inline script. Disconnect clears local memory; server-side revocation is an owner action.
- `actual_mobile_adapter.py`: review-only ASGI adapter for fixed local loopback; the backend must supply trusted paired-device authentication and owner-token detection, plus existing request-bound delivery acknowledgement. This file is not a deployable TLS/tailnet configuration.
- `private_tls_adapter_review.py`: additionally constrains the trusted loopback proxy to explicitly configured external Host/Origin and owner identity scope, strips forwarded metadata, and still independently requires backend device pairing. All live hostname, identity, route and token settings are intentionally absent.
- `ui_protocol_test.js`: synthetic protocol fixtures using mock fetch, no network.

Run the standalone tests with Python 3.12+ and Node.js (no extra dependencies):

```sh
python -I -B -S review/r5/review_body_contract.py
node review/r5/ui_protocol_test.js
```

Validation observed in an isolated review: 60 request-contract tests, 32 client protocol tests, then 33 in-process actual synthetic backend checks including actual local inference and role/revocation boundaries. A one-shot actual native loopback HTTP fixture passed 26 checks including real local inference, pairing and revocation. After repairing the supervisor's exit-code capture, a fresh isolated run passed all 26 checks again, client and server both returned exit code 0, and the exact temporary listener and worker were independently confirmed gone. No real customer records, real device tokens, private network information or production state are included.

A temporary private TLS transport check passed: exact review HTML over trusted HTTPS, anonymous health denied, owner route rejected, wrong Origin denied. The isolated route and worker were removed successfully. No phone pairing request arrived before the one-time test code expired; actual phone acceptance remains open.

Remaining before deployment: actual browser/phone UI and pairing acceptance, reviewed runtime integration, recovery and rollback gates. Do not expose this review directory as a public or unrestricted service.
