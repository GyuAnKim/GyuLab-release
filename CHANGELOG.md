# Changelog

All notable changes to GyuLab's portable installer and public release preparation are documented in this file.

## [0.1.1]

- Use installer-configured domains for the private administrator site, database consoles, developer portal, and showcase. The optional sites and home links default to disabled.
- Remove previous deployment-specific branding and hostnames from the source and built frontend.

## [0.1.0]

### Added
- Read-only host preflight checker (`installer/preflight.py`) validating Ubuntu 24.04, x86_64/aarch64, free disk space, existing GyuLab paths, and port conflicts.
- Interactive public site configuration collector (`installer/setup_config.py`) rejecting credentials and unsafe hostnames.
- Configuration and template renderer (`installer/render_config.py`) for Nginx sites, TLS snippet (`nginx/snippets/gyulab-ssl.conf`), private BIND DNS zone, systemd units/drop-ins, and browser runtime config (`gyulab-config.js`).
- Offline per-install Root CA and wildcard leaf certificate generator (`installer/generate_pki.py`) and staging verifier (`installer/verify_stage.py`).
- Staged host installation engine (`installer/install_engine.py`) with conflict refusal, secret-free state tracking (`/var/lib/gyulab-install/state.json`), idempotent re-runs, failure rollback, and `bootstrap-admin` integration.
- Operational CLI (`installer/ops.py`) providing `version`, `status`, `doctor`, `backup`, atomic `update` (with provisioning lock check and automatic rollback), manual `rollback`, and data-preserving `uninstall`.
- Unified `install.sh` entrypoint for fresh installations and updates.
- Release candidate allowlist, secret scanner, and staging tool (`scripts/audit_release_sources.py`, `scripts/release_source_inventory.py`, `scripts/stage_release_candidate.py`).
- Versioned installation archive with built frontend assets and a SHA-256 checksum.

### Changed
- Removed personal domain, account, and server-ID defaults from fresh installations while preserving backward compatibility for existing servers.
- Separated optional Developer Portal and Public Showcase sites so both stay disabled by default on new installs.

### Fixed
- Allow a fresh installation to start the management worker before Tailscale is installed.
