# GyuLab

[English](README.en.md)

GyuLab은 개인 Ubuntu 서버에서 프로젝트, 데이터베이스와 배포 작업을 관리하기 위한 플랫폼이다. Ubuntu 24.04에 설치하려면 GitHub Releases에서 설치 패키지와 `SHA256SUMS`를 내려받아 설치 가이드를 따른다.

## 주요 문서

- [공개 배포 로드맵](docs/RELEASE_ROADMAP.md)
- [설치 및 운영 가이드](docs/INSTALL_GUIDE.md)
- [신규 설치 설계](docs/INSTALLATION_DESIGN.md)
- [사전 점검 가이드](docs/PREFLIGHT.md)
- [초기 설정 가이드](docs/SETUP_CONFIG.md)
- [저장 용량 가이드](docs/STORAGE_CAPACITY.md)
- [Ubuntu 24.04 VM 검증 체크리스트](docs/VM_VERIFICATION_CHECKLIST.md)
- [보안 정책](SECURITY.md) · [변경 기록](CHANGELOG.md) · [라이선스 (MIT)](LICENSE)

## 빠른 사전 점검 (호스트 변경 없음)

```sh
python3 -m installer.setup_config /tmp/gyulab-site.json
bash install.sh --check /tmp/gyulab-site.json
bash install.sh --prepare /tmp/gyulab-site.json /tmp/gyulab-stage
```

이 명령은 공개 설정 수집, 읽기 전용 점검, 그리고 소스 트리 밖 새 디렉터리에 대한 staging·PKI 생성 및 검증만 수행한다. 비밀번호·토큰·개인키·DB·백업을 저장소에 추가하지 않는다.
