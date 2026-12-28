# GyuLab 설치 및 운영 가이드

## 1. 설치 환경 및 다운로드

- **OS**: Ubuntu 24.04 LTS (`x86_64` 또는 `aarch64`)
- **디스크 여유 공간**: 최소 20 GiB
- **필수 포트**: 사설 설치 기준 `80/tcp`, `443/tcp`, `53/udp`, `53/tcp`, `127.0.0.1:8001`이 미사용 상태여야 함
- **주의**: 기존 서비스나 GyuLab 데이터가 이미 있는 경로는 자동 덮어쓰지 않고 중단한다.

GitHub Releases에서 `gyulab-v0.1.1.tar.gz`와 `SHA256SUMS`를 같은 디렉터리에 내려받는다. 설치 패키지에 빌드된 관리자 화면이 들어 있다. GitHub의 기본 Source code 압축 파일이나 Git 체크아웃으로 설치할 경우 `frontend`에서 Node.js 22로 `npm ci && npm run build`를 먼저 실행한다.

```bash
sha256sum -c SHA256SUMS &&
  tar -xzf gyulab-v0.1.1.tar.gz &&
  cd gyulab-v0.1.1
```

새 설치에 필요한 호스트 패키지를 준비한다. Nginx 패키지 설치 후 기본 서비스가 80번 포트를 사용 중이면, 설치 전 해당 포트를 비워야 한다.

```bash
sudo apt-get update
sudo apt-get install python3-venv nginx openssl bind9-utils git docker.io curl
```

## 2. 설정 파일 작성 및 사전 점검 (호스트 변경 없음)

설치자가 사설 도메인과 관리자 호스트를 정한다. 예를 들어 사설 도메인이 `team.internal`이고 관리자 라벨이 `control`이면 관리자 주소는 `https://control.team.internal`이다. DB 콘솔도 같은 사설 도메인을 사용한다. 개발자 포털과 쇼케이스 호스트는 각 기능을 사용할 때만 입력한다.

공개 쇼케이스의 별도 정적 화면과 선택 사이트의 외부 DNS·TLS 연결은 별도 배포가 필요하다. 기본 설치에서는 두 호스트를 비워 둔다.

이전 수동 설치를 업데이트할 경우 기존 주소를 유지하려면 업데이트 전에 관리 API와 worker에 현재 호스트의 `GYULAB_DEVELOPER_HOST`, `GYULAB_SHOWCASE_HOST`, `GYULAB_CONSOLE_DOMAIN`을 명시하고 브라우저의 `gyulab-config.js`에 기존 링크를 설정한다. 설치기가 이미 생성한 설정을 사용하는 사이트는 기존 설정을 계속 읽는다.

```bash
# 1) 설치별 공개 설정 수집 (비밀번호·키 입력 없음)
python3 -m installer.setup_config /tmp/gyulab-site.json

# 2) 읽기 전용 사전 점검
bash install.sh --check /tmp/gyulab-site.json

# 3) 설정·PKI staging 생성 및 검증 (소스 트리 밖 새 디렉터리)
bash install.sh --prepare /tmp/gyulab-site.json /tmp/gyulab-stage
```

## 3. 호스트 설치

```bash
sudo bash install.sh --apply /tmp/gyulab-site.json /tmp/gyulab-stage
```

설치 중 `bootstrap-admin` 단계에서 최초 관리자 이름·이메일·비밀번호(비표시 입력)를 설정한다. 첫 로그인 시 인증 앱(TOTP) MFA 등록이 필수다.

관리자 PC에서 설정한 관리자 도메인이 서버의 사설 IP로 해석되도록 DNS를 구성하고, 서버의 `/etc/gyulab/pki/rootCA.crt`를 신뢰 루트 인증서로 등록한다. 브라우저에서 관리자 도메인의 HTTPS 주소를 열어 로그인한다.

## 4. 운영 명령

| 명령 | 설명 |
| --- | --- |
| `bash install.sh --version` | 패키지 버전과 설치된 버전·상태 확인 |
| `bash install.sh --status` | 설치 경로 및 systemd 서비스 상태 확인 |
| `bash install.sh --doctor` | 필수 설정·PKI·Nginx·systemd 파일 무결성 점검 |
| `sudo bash install.sh --backup [/백업/경로]` | 사이트 설정과 관리 API 데이터 스냅샷 생성 |
| `sudo bash install.sh --update [/새/소스]` | 프로비저닝 잠금 확인 후 사전 백업·원자적 코드 교체 (실패 시 자동 복구) |
| `sudo bash install.sh --rollback [--snapshot /경로]` | 코드·프런트엔드를 이전 스냅샷으로 복구 (사용자 데이터 유지) |
| `sudo bash install.sh --uninstall` | 서비스·코드 제거 (데이터·백업·PKI는 기본 보존) |

데이터까지 영구 삭제하려면 명시적 확인 문구가 필요하다:

```bash
sudo bash install.sh --uninstall --purge-data --confirm-purge DELETE-GYULAB-DATA
```

## 5. 디렉터리 구조

- **코드 (root 소유, 서비스 계정 읽기 전용)**: `/opt/gyulab-management`
- **정적 관리자 UI**: `/srv/projects/admin/public` (사이트 설정: `gyulab-config.js`)
- **사이트 설정 및 PKI**: `/etc/gyulab/site.json`, `/etc/gyulab/pki/`
- **애플리케이션 데이터 (소스 교체 경로 밖)**: `/var/lib/gyulab-management`
- **설치 상태 및 롤백 스냅샷**: `/var/lib/gyulab-install/`
- **백업**: `/var/lib/gyulab/backups`
