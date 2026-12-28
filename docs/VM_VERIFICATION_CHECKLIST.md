# Clean Ubuntu 24.04 VM Verification Runbook

이 문서는 GyuLab 공개 릴리스 게이트를 통과하기 위해 **개발 서버 자료가 전혀 없는 깨끗한 Ubuntu 24.04 LTS VM**에서 수행해야 하는 검증 절차를 정리한다.

## 사전 준비

- Ubuntu 24.04 LTS VM (WSL과 분리, 20 GiB+ 여유 공간, 고정 사설 IP 할당)
- 필수 패키지 설치: `python3`, `python3-venv`, `openssl`, `nginx`, `bind9`, `docker.io`, `nodejs`, `npm`
- `scripts/stage_release_candidate.py`로 생성한 후보 소스만 VM으로 복사 (개인 `.env`, 키, DB, `.tar.gz` 제외)
- VM 내에서 프런트엔드 빌드 완료: `cd frontend && npm ci && npm run build`

## 검증 시나리오

### 1. 사전 점검 및 staging 생성
- [ ] `python3 -m installer.setup_config /tmp/site.json`으로 새 도메인(예: `lab.internal`, `admin.lab.internal`)과 VM 사설 IP 입력
- [ ] `bash install.sh --check /tmp/site.json` 통과 확인
- [ ] `bash install.sh --prepare /tmp/site.json /tmp/stage` 성공 확인
- [ ] `/tmp/stage/pki/*.key` 권한이 `0600`이고 `openssl verify` 통과 확인

### 2. 충돌 감지 및 실패 복구 시험
- [ ] 임시로 443 포트를 점유한 상태에서 `--check`가 차단되는지 확인
- [ ] 포트 점유 해제 후 실제 설치 진행

### 3. 최초 설치 및 MFA 로그인
- [ ] `sudo bash install.sh --apply /tmp/site.json /tmp/stage --allow-unverified-vm` 실행
- [ ] `bootstrap-admin` 프롬프트에서 관리자 생성 (비밀번호 비표시 입력)
- [ ] `sudo bash install.sh --doctor` → `"healthy": true` 확인
- [ ] `sudo bash install.sh --status` → worker/api 서비스 `active` 확인
- [ ] `/var/lib/gyulab-install/state.json`에 비밀번호·개인키·토큰이 없는지 확인
- [ ] 동일 명령 재실행 시 `already_installed`로 멱등하게 종료되는지 확인
- [ ] 생성된 `rootCA.crt`를 클라이언트에 신뢰 등록 후 `https://admin.<domain>` 접속 → 로그인 → TOTP MFA 등록 및 재로그인 확인

### 4. 재부팅 복구 및 기본 기능
- [ ] `sudo reboot` 후 `gyulab-management-worker`, `gyulab-management-api`, `nginx`, `docker` 자동 기동 확인
- [ ] 대시보드에서 샘플 프로젝트 생성·배포 및 DB 연결 확인

### 5. 백업, 업데이트, 롤백, 데이터 보존 제거
- [ ] `sudo bash install.sh --backup` 실행 및 `manifest.json` 해시 확인
- [ ] `sudo bash install.sh --update --allow-unverified-vm` 실행 후 `gyulab-config.js` 및 기존 관리자 계정 보존 확인
- [ ] `sudo bash install.sh --rollback` 실행 후 정상 복구 확인
- [ ] `sudo bash install.sh --uninstall` 실행 후 `/var/lib/gyulab-management`와 `/var/lib/gyulab/backups`가 보존되는지 확인

## 릴리스 게이트 해제 조건

위 1~5 항목이 모두 통과하고, 운영 서버 Core 스크립트 대조(`scripts/core_source_inventory.py`)와 최종 Git 이력 비밀정보 감사가 완료되면 `install.sh`의 `--allow-unverified-vm` 게이트를 제거하고 첫 GitHub Release 태그를 생성한다.
