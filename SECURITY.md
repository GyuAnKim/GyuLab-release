# Security Policy

## Supported Versions

Security fixes are provided for the latest published GyuLab release.

## Reporting a Vulnerability

Please **do not** open a public GitHub issue for security vulnerabilities.

Instead, report vulnerabilities privately through GitHub Security Advisories (Private Vulnerability Reporting) on the repository, including:

- Affected component (Management API, root worker, installer, Nginx/DNS/PKI templates, or frontend)
- Reproduction steps or proof of concept
- Expected impact and any suggested mitigation

## Security Design Principles

- **No bundled secrets**: Release archives and repositories never include `.env` files, passwords, API tokens, SSH private keys, Root CA private keys, or database dumps.
- **Privilege separation**: The Management API runs as an unprivileged system user (`gyulab-management`) with systemd sandboxing (`ProtectSystem=strict`, `NoNewPrivileges=yes`, `UMask=0077`). Host infrastructure mutations run only through the administrator-gated worker and `/run/lock/gyulab-provision.lock`.
- **Private by default**: Fresh installations expose only the private internal admin host and internal database consoles. Optional public sites (`developerHost`, `showcaseHost`) remain disabled unless explicitly configured.
- **Protected bootstrap & MFA**: Initial administrator creation (`bootstrap-admin`) refuses to overwrite existing users, reads passwords without echoing, stores only password hashes, and requires authenticator-app TOTP MFA enrollment at first login.
- **Data preservation**: Application data (`/var/lib/gyulab-management`), backups (`/var/lib/gyulab/backups`), and project storage (`/srv/projects`) live outside source replacement paths and are preserved by default during updates, rollbacks, and uninstallation.
