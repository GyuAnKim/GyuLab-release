# GyuLab

[한국어](README.md)

GyuLab is a self-hosted platform for managing projects, databases, and deployments on your own Ubuntu server. To install it on Ubuntu 24.04, download the installation archive and `SHA256SUMS` from [GitHub Releases](https://github.com/GyuAnKim/GyuLab-release/releases/latest) and follow the installation guide.

## Documentation

- [Public release roadmap](docs/RELEASE_ROADMAP.en.md)
- [Installation and operations guide](docs/INSTALL_GUIDE.en.md)
- [Fresh installation design](docs/INSTALLATION_DESIGN.en.md)
- [Preflight guide](docs/PREFLIGHT.en.md)
- [Site configuration guide](docs/SETUP_CONFIG.en.md)
- [Storage capacity guide](docs/STORAGE_CAPACITY.en.md)
- [Ubuntu 24.04 VM verification checklist](docs/VM_VERIFICATION_CHECKLIST.en.md)
- [Security policy](SECURITY.md) · [Changelog](CHANGELOG.md) · [MIT license](LICENSE)

## Quick preflight

```sh
python3 -m installer.setup_config /tmp/gyulab-site.json
bash install.sh --check /tmp/gyulab-site.json
bash install.sh --prepare /tmp/gyulab-site.json /tmp/gyulab-stage
```

These commands collect non-secret site settings, run read-only host checks, and generate and verify configuration and PKI material in a new staging directory outside the source tree. Keep passwords, tokens, private keys, databases, and backups out of the repository.
