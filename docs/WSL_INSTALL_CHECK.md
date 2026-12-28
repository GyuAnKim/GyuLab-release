# WSL 설치 전 점검 기록

2026-12-27, Ubuntu-24.04 on WSL 2, x86_64. Docker Desktop WSL integration returned Docker Server 29.5.3.

`python3 -m installer.preflight installer/example-config.json` returned `candidate` with no blockers. Python 3, systemctl, Docker, Git, and OpenSSL were present; Nginx was absent. This command only inspected the host. It did not install GyuLab, modify services, provision DNS or certificates, or test a login.

The example config contains placeholder hostnames and no credentials. A real install must use a fresh, installation-specific config stored outside the source tree. WSL is useful for command and container checks; the release acceptance test remains a clean Ubuntu VM or separate server with working private DNS and HTTPS.

The `candidate` result means that this host passed the checks implemented so far. It is not installation approval or evidence that the installer exists. The current tree does not contain a working `install.sh`.
