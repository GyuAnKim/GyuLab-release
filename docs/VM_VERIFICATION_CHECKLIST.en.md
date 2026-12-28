# Clean Ubuntu 24.04 VM verification runbook

[한국어](VM_VERIFICATION_CHECKLIST.md) · [English documentation](../README.en.md#documentation)

Use this checklist to verify a release on a clean Ubuntu 24.04 LTS VM with no development server data. The commands use the current release CLI.

## Prepare the VM

- Allocate at least 20 GiB of free disk space and a stable private IP address.
- Install the host prerequisites listed in the [installation guide](INSTALL_GUIDE.en.md).
- Verify and unpack the release archive. If testing from source, use the audited release candidate and build the frontend with `npm ci && npm run build` in `frontend`.
- Keep personal environment files, keys, databases, and unrelated archives out of the VM.

## 1. Run preflight and prepare staging

- [ ] Run `python3 -m installer.setup_config /tmp/site.json` and choose a new private domain, administrator label, and VM private IP.
- [ ] Confirm that `bash install.sh --check /tmp/site.json` passes.
- [ ] Run `bash install.sh --prepare /tmp/site.json /tmp/stage`.
- [ ] Verify that keys under `/tmp/stage/pki/` have mode `0600` and that `openssl verify` succeeds.

## 2. Verify conflict detection

- [ ] Temporarily bind port 443 and confirm that preflight blocks installation.
- [ ] Release the port before installing.

## 3. Install and enroll in MFA

- [ ] Run `sudo bash install.sh --apply /tmp/site.json /tmp/stage`.
- [ ] Create the administrator account at the `bootstrap-admin` prompt and check that the password input stays hidden.
- [ ] Confirm that `sudo bash install.sh --doctor` returns `"healthy": true`.
- [ ] Confirm that `sudo bash install.sh --status` reports the worker and API as active.
- [ ] Inspect `/var/lib/gyulab-install/state.json` for passwords, private keys, or tokens.
- [ ] Repeat `--apply` and verify that the installer returns `already_installed`.
- [ ] Trust `rootCA.crt` on the client, open the chosen administrator HTTPS address, enroll in TOTP MFA, and sign in again.

## 4. Reboot and exercise the core features

- [ ] Run `sudo reboot` and confirm that `gyulab-management-worker`, `gyulab-management-api`, `nginx`, and `docker` start again.
- [ ] Create and deploy a sample project, then verify its database connection from the dashboard workflow.

## 5. Verify backup, update, rollback, and uninstall

- [ ] Run `sudo bash install.sh --backup` and verify the hashes in `manifest.json`.
- [ ] Run `sudo bash install.sh --update` and check that the browser settings and administrator account survive.
- [ ] Run `sudo bash install.sh --rollback` and check that the previous build works.
- [ ] Run `sudo bash install.sh --uninstall` and confirm that `/var/lib/gyulab-management` and `/var/lib/gyulab/backups` remain.

Record the release tag, commit, VM configuration, and installer output. Review the published Git history and release assets for credentials. If production Core parity is part of the verification, compare the production scripts using `scripts/core_source_inventory.py`.
