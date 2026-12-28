# Fresh installation preflight

[한국어](PREFLIGHT.md) · [English documentation](../README.en.md#documentation)

Run the read-only preflight on the Ubuntu host where you plan to install GyuLab. It checks for conflicts without installing packages, creating accounts, deleting files, or modifying Docker, Nginx, or systemd. The [installation guide](INSTALL_GUIDE.en.md) covers the subsequent stages.

Prepare a site settings JSON file using the [example configuration](../installer/example-config.json) or the [interactive setup command](SETUP_CONFIG.en.md). Keep credentials and keys out of this JSON.

```sh
python3 -m installer.preflight installer/example-config.json
```

The JSON result reports `candidate` if the checks pass and `blocked` if the host fails a check. The corresponding exit codes are 0 and 2. The installer separately verifies permissions, locking, and backup requirements.

## What preflight checks

- Ubuntu release information and CPU architecture. The current installer targets Ubuntu 24.04 on `x86_64` or `aarch64`.
- Existing GyuLab configuration, service, and data paths. A fresh installation stops when it encounters existing managed paths. Preflight leaves the existing files in place.
- Listeners on TCP ports 80, 443, and 8001 using `/proc/net/tcp` and `/proc/net/tcp6`. It also checks port 18785 for the Developer Portal and 18788 for the Showcase when those hosts are configured. An unreadable listener table blocks preflight.
- Free space on the root filesystem and availability of host tools. The current check requires at least 20 GiB free. Consult the installation guide for dependency installation.
- The target filesystems for `/var/lib/gyulab`, `/var/lib/gyulab-management`, `/var/lib/docker`, `/srv/projects`, `/srv/backups`, and `/opt/gyulab-management`. The `plannedStoragePaths` report includes the closest existing parent, device ID, total capacity, and free space.
- Existing shared paths such as `/srv/projects`, `/srv/scripts`, and Nginx or BIND directories. The installer separately checks ownership and configuration where applicable.

## What requires separate verification

Check DNS resolution, certificate issuance and trust, Tailscale or tunnel accounts, database compatibility, Nginx syntax, running systemd services, backup and restore, and Git history for secrets separately. Listener inspection reflects current use, so services started later can still create conflicts.

If a target directory does not exist, preflight uses the nearest existing parent to identify its filesystem. Mounting a disk later can change the result. The retention policy monitors the root filesystem, so preflight lists separate filesystems under `separateStoragePaths` and blocks a fresh installation if a planned storage path uses one. See the [storage guide](STORAGE_CAPACITY.en.md) for how initial limits are chosen.
