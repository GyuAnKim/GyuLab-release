# GyuLab installation and operations guide

[한국어](INSTALL_GUIDE.md) · [English documentation](../README.en.md#documentation)

## 1. Requirements and download

- Ubuntu 24.04 LTS on `x86_64` or `aarch64`.
- At least 20 GiB of free disk space.
- For a private installation, keep `80/tcp`, `443/tcp`, `53/udp`, `53/tcp`, and `127.0.0.1:8001` available. The installer stops if it finds conflicting services or existing GyuLab data.

Download `gyulab-v0.1.1.tar.gz` and `SHA256SUMS` into the same directory. The installation archive includes the built administrator UI. If you use GitHub's source archive or a Git checkout, run `npm ci && npm run build` in `frontend` using Node.js 22 before installation. [GitHub Releases](https://github.com/GyuAnKim/GyuLab-release/releases/latest)

```bash
sha256sum -c SHA256SUMS &&
  tar -xzf gyulab-v0.1.1.tar.gz &&
  cd gyulab-v0.1.1
```

Install the host dependencies. If the default Nginx service starts listening on port 80, free that port before running the installer.

```bash
sudo apt-get update
sudo apt-get install python3-venv nginx openssl bind9-utils git docker.io curl
```

## 2. Create site settings and run preflight

Choose a private domain and an administrator hostname label. For example, `team.internal` with the label `control` gives you `https://control.team.internal`. Database consoles use the same private domain.

Leave the Developer Portal and Public Showcase hostnames blank unless you plan to use those features. The showcase's separate static UI and external DNS and TLS for optional sites require a separate deployment.

For an older manual installation, explicitly configure `GYULAB_DEVELOPER_HOST`, `GYULAB_SHOWCASE_HOST`, and `GYULAB_CONSOLE_DOMAIN` for both the Management API and the worker before updating if you need to retain those addresses. Set the corresponding browser links in `gyulab-config.js`. Sites already configured by the installer continue to read their existing site settings.

```bash
# Collect non-secret site settings.
python3 -m installer.setup_config /tmp/gyulab-site.json

# Check the host without modifying it.
bash install.sh --check /tmp/gyulab-site.json

# Generate and verify configuration and PKI in a new staging directory.
bash install.sh --prepare /tmp/gyulab-site.json /tmp/gyulab-stage
```

## 3. Install and sign in

```bash
sudo bash install.sh --apply /tmp/gyulab-site.json /tmp/gyulab-stage
```

The `bootstrap-admin` step prompts for the initial administrator's name, email address, and password. The password prompt hides input. The first sign-in requires enrollment in time-based one-time password (TOTP) MFA using an authenticator app.

Configure the administrator's computer to resolve the administrator hostname to the server's private IP address. Import the server's `/etc/gyulab/pki/rootCA.crt` as a trusted root certificate on that computer, then open the administrator's HTTPS address in a browser.

## 4. Operations

| Command | Purpose |
| --- | --- |
| `bash install.sh --version` | Show the package version and the installed version and state. |
| `bash install.sh --status` | Show installation paths and systemd service state. |
| `bash install.sh --doctor` | Check the required configuration, PKI, Nginx, and systemd files. |
| `sudo bash install.sh --backup [/backup/path]` | Back up site settings and Management API data. |
| `sudo bash install.sh --update [/new/source]` | Check the provisioning lock, back up the installation, and replace code atomically. Recover automatically if the update fails. |
| `sudo bash install.sh --rollback [--snapshot /path]` | Restore code and frontend assets from a snapshot while preserving user data. |
| `sudo bash install.sh --uninstall` | Remove services and code while keeping data, backups, and PKI by default. |

Permanent data removal requires the explicit confirmation phrase.

```bash
sudo bash install.sh --uninstall --purge-data --confirm-purge DELETE-GYULAB-DATA
```

## 5. Installed paths

| Path | Purpose |
| --- | --- |
| `/opt/gyulab-management` | Root-owned code with read-only access for the service account. |
| `/srv/projects/admin/public` | Static administrator UI and browser settings in `gyulab-config.js`. |
| `/etc/gyulab/site.json`, `/etc/gyulab/pki/` | Site settings and PKI. |
| `/var/lib/gyulab-management` | Application data outside the code replacement path. |
| `/var/lib/gyulab-install/` | Installation state and rollback snapshots. |
| `/var/lib/gyulab/backups` | Backups. |
