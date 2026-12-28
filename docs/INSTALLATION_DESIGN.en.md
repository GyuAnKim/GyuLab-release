# GyuLab fresh installation design

[한국어](INSTALLATION_DESIGN.md) · [English documentation](../README.en.md#documentation)

This design draft describes the original installer scope and safety requirements. Use the [installation and operations guide](INSTALL_GUIDE.en.md) for current commands and supported installation steps.

## First release goals

Install a private management dashboard on a new Ubuntu server, create the first administrator account, and enable core project, deployment, and backup operations. Leave the Developer Portal, Public Showcase, public tunnels, and external domains disabled on a default installation.

The host runs the Management API, restricted root worker, Nginx, and systemd services. Docker and Compose run projects and databases. The [host configuration notes](PORTABLE_HOST_CONFIG.md) describe the environment variables and optional sites in Korean. See the [storage guide](STORAGE_CAPACITY.en.md) for initial retention limits.

## Installer-controlled values

| Setting | When it is set | Requirements |
| --- | --- | --- |
| Initial administrator name and sign-in email | During account creation | The installer prompts for both fields. |
| Initial administrator password and MFA | At the hidden terminal prompt and first sign-in | Passwords stay out of command arguments, configuration files, and logs. |
| Server display name | During setup | Distinct from the operating system hostname. |
| Product display name | Defaults to GyuLab | The design treats product branding and a server's display name as separate settings. |
| Private domain and access method | During site setup | The administrator hostname is one level below the internal domain. Database consoles share that domain. DNS, certificates, Nginx, and the API origin must agree. |
| Public domains | When enabling an optional site | Use domains that the operator controls. |
| Developer Portal and Public Showcase | Configure each independently | Both are disabled by default. |

The installer can use fixed Linux service account names for internal services. Personal Ubuntu usernames stay out of the package. Generate database credentials, service keys, a Root CA, and server keys for each installation. Keep personal SSH keys and Cloudflare or Tailscale tokens out of the distribution.

## Installation flow

1. **Preflight.** Check the Ubuntu version, CPU architecture, disk space, existing GyuLab paths, and listening ports. See the [preflight guide](PREFLIGHT.en.md).
2. **Collect settings and prepare staging.** Collect non-secret site settings and use `install.sh --prepare` to create configuration and per-installation PKI in a protected directory. `verify_stage.py` checks the file list, contents, symlinks, permissions, and certificate hostnames. Handle external DNS and network enrollment separately.
3. **Prepare the host.** Make sure required packages, service accounts, and directories are available. Inspect existing services and configuration before writing files.
4. **Generate credentials.** Store generated database credentials, service keys, and PKI in protected paths. Check permissions and document backup and recovery procedures.
5. **Install services.** Install root-owned code, the restricted worker, the Management API, the static dashboard, and the necessary Nginx, DNS, and Docker configuration. Place application data and projects outside the source replacement path.
6. **Create the initial administrator.** `python -m app.cli bootstrap-admin` prompts for the name, email, and hidden password. It stops if users already exist and requires MFA enrollment at the first sign-in.
7. **Verify the installation.** Check service status, private HTTPS access, sign-in, MFA, and basic project and database operations. Give the operator the configured address and next steps.

## Installation and operations safeguards

- The installer can run as root. Dashboard infrastructure changes use the administrator-only worker and `/run/lock/gyulab-provision.lock`.
- If preflight fails, stop before making host changes. Check ownership and conflicts and create recovery copies before replacing configuration.
- Keep installation state in a product-specific, root-protected path. Record the step and safe error codes. Keep passwords, tokens, keys, and environment dumps out of state and logs.
- A repeat invocation should recognize the same completed installation. Conflicting installations and unexpected existing configuration require operator review.
- Check the current version, active operations, the provisioning lock, and backup state before updating. Use separate procedures for code rollback and user data restoration.
- Separate removal of services and code from permanent data removal. Require an explicit choice to purge data.

## Optional features

- **Developer Portal.** Use an operator-controlled hostname. Verify developer permissions, MFA, and the API allowlist before enabling access. Administrator operations must remain restricted.
- **Public Showcase.** Deploy its separate static build with operator-provided site information and a hostname. Keep the explicit project publishing workflow.
- **External access providers.** The operator configures external DNS, TLS, tunnel accounts, and tokens. Keep the private Management API off the public gateway.

## Documentation and acceptance checks

| Documentation | When to prepare it | Verification |
| --- | --- | --- |
| File and secret audit | Before packaging | Compare the staged files with the final Git history and distribution archive. |
| System requirements and installation | Alongside installer implementation | Install on a new VM using the guide. |
| Site, domain, and MFA configuration | Alongside configuration support | Verify using a different username and domain. |
| Backup, update, recovery, and removal | Alongside the operations CLI | Exercise failure recovery and data preservation. |
| Security policy, changelog, and license | Before publication | Check the repository and installation package. |

Acceptance requires a fresh VM with no development server data. Test installation, reboot, sign-in, project creation and deployment, database access, backups, updates, and failure recovery. Run the relevant Python tests and frontend build after changes to the backend or UI. [VM verification runbook](VM_VERIFICATION_CHECKLIST.en.md)
