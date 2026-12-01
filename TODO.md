# Release and portability checklist

- [ ] Verify dependencies and Python version on Windows, Linux, and macOS in a clean environment.
- [ ] Run the included test suite and record the Python/OS versions and result.
- [ ] Review all files for secrets and home-network/device identifiers before every release.
- [ ] Confirm local-first behavior when Ollama is available and local fallback when cloud is unavailable.
- [ ] Verify per-request and monthly cloud budgets against current provider pricing.
- [ ] Verify owner-only approval and paired-phone revocation flows.
- [ ] Keep router audit access disabled by default; test only with a dedicated restricted SSH key.
- [ ] Add installation and upgrade instructions for each supported OS after validation.
- [ ] Keep firmware, model weights, API keys, certificates, databases, logs, and raw conversation exports out of the repository.
