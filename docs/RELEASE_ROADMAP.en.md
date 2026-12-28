# GyuLab public release roadmap

[한국어](RELEASE_ROADMAP.md) · [English documentation](../README.en.md#documentation)

This is the planning record for the first public release. The open items below reflect the scope of that plan. For current installation commands and artifacts, see the [installation guide](INSTALL_GUIDE.en.md) and [GitHub Releases](https://github.com/GyuAnKim/GyuLab-release/releases/latest).

## First release scope

- Reproduce the private administrator dashboard, initial account creation and MFA, core project and database operations, backups, and updates on a new Ubuntu server.
- Run the Management API, restricted root worker, Nginx, and systemd on the host. Use Docker and Compose for projects and databases.
- Keep the Developer Portal and Public Showcase optional. Verify public tunnel access and external domains separately before enabling them.
- Keep installation-specific data, passwords, tokens, SSH private keys, and Root CA private keys out of the repository and release archive.

## Planning baseline

| Area | Work recorded in the original plan | Verification or follow-up |
| --- | --- | --- |
| Source selection | Candidate inventory, ignore rules, and allowlist checks | Compare production Core, confirm the public file list, and inspect the final archive. |
| Portable configuration | API, frontend, and selected Core hostname settings, plus private BIND zone generation | Verify DNS, Nginx, and PKI integration and remove deployment-specific hostname and account dependencies. |
| Preflight | Ubuntu 24.04, x86_64/aarch64, 20 GiB free space, paths, ports, and storage checks | Confirm CPU and memory requirements, repeat checks immediately before installation, and verify a real installation. |
| First account | Hidden password entry in the administrator CLI | Integrate account creation and MFA into installation and check retries. |
| Capacity | Initial retention limits based on disk size | Measure typical installation usage and assess separate filesystem support. |
| Operations | Update and verification scripts for an existing server | Provide portable update, migration, backup, recovery, and removal commands. |
| Publication | Draft documentation and local tests | Use a clean Git repository, CI, a security review, VM verification, and a tagged release. |

## 1. Confirm source and publication scope

- Compare production Core script versions and settings against the release candidates using read-only access. Use an operator-provided report when access requires privileges.
- Select the canonical Core scripts and keep existing server-specific update scripts separate from portable installation sources. The plan included a metadata and hash comparison tool for 21 Core scripts. See the [Core verification notes](CORE_SOURCE_VERIFICATION.md) in Korean.
- Allowlist the files included in Git and the archive. Exclude local archives, dependencies, caches, environment files, databases, keys, and personal work logs.
- Build a fresh staging directory from the allowlist and confirm its paths and hashes. The staged source and templates should be reproducible.

## 2. Finish installation-specific infrastructure

- Generate the private DNS zone, Nginx routes, and systemd settings from the operator's domain and private IP.
- Issue a new Root CA and server certificate on the target host. Verify that SANs and CRL settings match the configured domain.
- Verify that API origin and trusted hosts, the worker, Core scripts, and static UI use the same site settings.
- Enable optional sites only after checking separate hostnames, DNS, TLS, and public access permissions. Move deployment-specific showcase branding and sample data into operator settings.
- Verify generated configuration in Ubuntu using a different domain, including live private HTTPS and project host routing.

## 3. Verify the fresh installation engine

- Recheck packages, hardware headroom, and conflicts before the installer changes the host. The initial preflight targets Ubuntu 24.04, x86_64 or aarch64, and 20 GiB free space.
- Verify the `install.sh` entry point and `installer/install_engine.py` on a clean VM. Exercise state tracking, conflict refusal, safe reruns, recovery after interruption, and service startup after reboot.
- Prepare the service user, root-owned code, protected state and key paths, and Docker, Nginx, DNS, API, and worker dependencies. Keep projects, databases, and backups outside code replacement paths.
- Recover configuration changed by a failed operation. Keep generated secrets out of logs and preserve user data. Verify service configuration, the provisioning lock, and privilege boundaries.

## 4. Protect the first account

- Collect site settings without secrets. Prompt for the administrator name and email separately, hide password input, and store only password hashes.
- Require MFA enrollment and preserve an existing account or authentication database. Keep default credentials, personal domains, SSH keys, and tokens out of the package.
- Show the configured address and next steps after installation. Keep one-time secrets out of logs, documentation, and state files.
- Repeat account creation, MFA, and sign-in with two sets of installation settings to verify independent accounts and keys.

## 5. Exercise update, backup, recovery, and removal

- Record release and schema versions. Before updating, check compatibility, free space, active tasks, the provisioning lock, and backup state.
- Replace code and configuration atomically. Provide recovery for failed data migrations and handle application data restoration separately from code rollback.
- Verify the `installer/ops.py` commands exposed by `install.sh`: version, status, doctor, backup, update with automatic recovery, code rollback, and uninstall with data preservation by default.
- Test installation of a previous version, upgrade, injected failure, recovery, and data-preserving removal on a VM. Treat an administrator dashboard update button and permanent data purge as separate operations.

## 6. Verify the documentation on a clean host

- Start with no development server data. Repeat installation with different domains and users, a small disk, and pre-existing listeners on ports 80 or 443. Record which versions and architectures have been exercised.
- Test live sign-in and MFA, project creation and deployment, database connections, backup and restore, updates, reboot, and installation failure recovery. Inspect logs and the staging directory for leaked credentials.
- Publish accurate installation, configuration, domain, MFA, backup, update, removal, and development instructions. Have someone follow the guide independently in a supported environment.

## 7. Publish a tagged release

- Include the README, MIT license, security policy, changelog, installation guide, and VM verification checklist.
- Publish only the audited files in a fresh Git repository. Audit tracked files, Git history, and the release archive, and rotate any actual credentials found during the review.
- Run CI for installer and backend tests, shell syntax, frontend lint and build, and release inventory checks.
- Record the Ubuntu verification result and archive checksum. Collect feedback on a candidate release before publishing a matching version tag and installation package.

The original next steps were to confirm the canonical Core sources, finish DNS, Nginx, PKI, and worker integration, and verify the installer and administrator flow on Ubuntu. Use the [VM verification runbook](VM_VERIFICATION_CHECKLIST.en.md) to repeat those checks against the release you intend to distribute.
