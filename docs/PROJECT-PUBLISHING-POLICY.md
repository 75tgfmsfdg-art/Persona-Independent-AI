# Project publishing and improvement policy

This document is the shared publication workflow for the project repositories listed in [PROJECT-REPOSITORIES.md](../PROJECT-REPOSITORIES.md).

## Ongoing publishing authority

The owner authorizes routine, verified project updates to the existing GitHub repositories without a separate final approval request. Apply this only to work that belongs in the named public project. Each update should be understandable, concise, reproducible for its stated target, and traceable to its sources.

This is an in-session publishing workflow. It does not promise that repositories update themselves when no project work is running.

## Before each publication

1. Confirm the repository and the project files that changed. Preserve unrelated local changes.
2. Check the source, version or revision, license, attribution, supported targets, and dependencies for imported material.
3. Review the change for secrets and private information. Never publish API keys, passwords, private keys, recovery codes, certificates, raw audit output, personal phone data, router backups, private addresses, or machine-specific identifiers.
4. Mark each result as verified, historical, inferred, or not yet verified. Do not turn a research lead into a flashing or repair recipe without exact-target evidence and a recovery path.
5. Run the relevant available checks and report what was and was not tested. Do not claim validation that was not performed.
6. Update the project README, task list, and source/evidence references without copying long logs or repeating facts already recorded elsewhere.
7. Commit the change to the existing repository and record its commit URL and relevant hashes when artifacts are released.

If a security or privacy problem is discovered in material already public, promptly stop reusing it, identify the affected account or artifact without reproducing its secret values, and notify the owner with containment and rotation steps. Removing a file from the current branch does not erase it from Git history or revoke a credential.

## Better methods and external contributions

Treat a newly suggested method as a lead. Record its source and date; check its maintenance, license, supported hardware/software versions, dependency chain, and known limitations. Compare it with the current procedure and validate it on a safe target or with a suitable simulation before replacing an established method.

When a credible alternative could materially improve reliability, safety, cost, or workflow, document the comparison and bring it to the owner for review. Do not silently change a validated device procedure based only on a forum post, popularity, or an AI-generated answer. Community sources can help discover options; confirm consequential steps against reliable evidence for the exact target.

## Publication boundary

Public repositories are curated project guides and source, not full copies of personal workspaces. Keep private evidence local or in owner-controlled encrypted storage. Use placeholders for environment-specific values, and explain how a reader supplies their own configuration securely.

## Release note

For each meaningful release, state what changed, what was verified, known limits, and how to recover or roll back where that applies. Keep the guide concise enough for first-time users while retaining the details needed to reproduce the result.
