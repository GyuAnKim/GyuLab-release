# Storage capacity and retention

[한국어](STORAGE_CAPACITY.md) · [English documentation](../README.en.md#documentation)

The current installer checks for at least 20 GiB of free space. Plan additional capacity for Ubuntu, Docker images, project builds, databases, logs, backups, and temporary copies during updates. Actual needs depend on the workload.

`installer/preflight.py` reports total capacity, free space, and device IDs for the root filesystem and planned storage paths. Disk-pressure monitoring currently uses `/`. For a fresh installation, preflight blocks planned project, backup, or Docker storage on a different filesystem. See the [preflight guide](PREFLIGHT.en.md) for details.

## Initial retention limits

When GyuLab creates the retention database, it scales its 256 GiB profile according to total root filesystem capacity. The values below are caps or free-space targets. Capacity planning for real project data and backups is still required.

| Root filesystem | Backup cap | Recycle cap | Log cap | Build cache cap | Free-space target |
| --- | ---: | ---: | ---: | ---: | ---: |
| 64 GiB | 5 GiB | 1.25 GiB | 0.75 GiB | 2.5 GiB | 12.5 GiB |
| 128 GiB | 10 GiB | 2.5 GiB | 1.5 GiB | 5 GiB | 25 GiB |
| 256 GiB or more | 20 GiB | 5 GiB | 3 GiB | 10 GiB | 50 GiB |

The calculation rounds down to whole MiB with a minimum of 1 MiB. The per-container log cap remains 30 MiB, and existing defaults for retention periods and disk usage warning levels apply.

GyuLab calculates these defaults once, when it creates the database. Existing installations keep their saved policy after a disk change. Use the administrator approval and preview workflow when changing retention settings.
