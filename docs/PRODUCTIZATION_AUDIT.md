# GyuLab 배포 준비 감사 (초안)

이 문서는 현재 Windows 작업 폴더를 읽기 전용으로 조사한 결과다. 실제 Ubuntu 서버의 설정과 데이터, 과거 배포 압축 파일 내부, Git 이력은 검사하지 않았다. 이 문서의 항목은 공개 가능 판정이 아니다.

## 조사 범위와 현재 상태

- 작업 폴더 루트는 현재 Git 저장소가 아니다 (`git status` 실패). 루트 `.gitignore`는 추가됐지만 `install.sh`, `update.sh`, `uninstall.sh`, 루트 `compose.yaml`은 없다.
- 루트에는 배포용 `.tar.gz` 파일 40개가 있고 `.storage-review/`에는 추가 압축 파일 4개와 배포 상태 파일이 있다. 릴리스 소스로 자동 포함하지 않는다.
- 주요 코드 후보는 `management-api/app/`, `management-api/deploy/`, `management-api/tests/`, `frontend/`, `showcase/`, `phase9-closeout/scripts/`, `phase9-work/templates/`다. 단계별 스크립트와 중복 파일 중 어느 버전을 정식 설치 소스로 쓸지는 아직 결정되지 않았다.
- `management-api/deploy/install.py`는 깨끗한 서버용 설치기가 아니다. 기존 Nginx 사이트, 관리자 정적 파일, `/etc/gyulab/pki/ca/rootCA.crt`, `gyuan` 계정을 요구한다. 실패 복구 일부와 설치 상태 기록은 있지만 전체 호스트 부트스트랩은 제공하지 않는다.
- `phase9-closeout/install_closeout.py` 역시 기존 `/srv/scripts`, 레지스트리, Nginx·DNS·PKI 구성을 기준으로 검사·갱신한다. 이 스크립트를 첫 설치 명령으로 사용하지 않는다.

## 배포 파일 분류 초안

| 분류 | 현재 파일 또는 경로 | 처리 방향 |
| --- | --- | --- |
| 제품 소스 후보 | `management-api/app/`, `frontend/src/`, `showcase/src/` | 실제 의존 관계를 확인해 릴리스에 포함. `showcase`는 선택 기능으로 제공 |
| 설치 템플릿 후보 | `management-api/deploy/*.service`, `*.conf`, `phase9-work/templates/fastapi/compose.yaml` | 호스트·도메인·경로를 매개변수화하고 새 서버용 설치 흐름에서 사용 |
| 기존 서버 갱신 도구 | `management-api/deploy/*_update.py`, `phase9-work/`, `phase9-closeout/` | 신규 설치기와 구분. 현행 정식 구성의 출처를 확인한 뒤 필요한 부분만 이관 |
| 문서 | `USER_GUIDE.md`, 하위 `README.md`, 새 `docs/` | 개인 서버 주소를 일반 설치 예시와 분리하여 개정 |
| 빌드 산출물 | `frontend/dist/`, `showcase/dist/`, `node_modules/`, `__pycache__/` | 소스 저장소에서 제외. 검증된 릴리스 빌드에 필요한 정적 파일만 별도로 포장 |
| 설치별 데이터 | DB 파일, 백업, `.env`, 토큰, SSH 개인키, Root CA 개인키, 실제 Nginx/DNS 설정 | 저장소와 배포 소스에서 제외. 대상 서버의 보호된 경로에서 생성·보관 |
| 로컬 작업 자료 | 루트 및 `.storage-review/`의 `.tar.gz`, 상태 파일, `memory-bank/` | 출처·내용 확인 전 제품 릴리스에 포함하지 않음 |

루트 `.gitignore`를 추가해 로컬 아카이브, 환경 파일, 키, DB, 빌드 산출물을 기본적으로 제외했다. 하지만 `gitignore`만으로는 이미 추적된 파일이나 배포 압축 파일의 내용이 안전해지지 않는다. 새 저장소 또는 릴리스 staging 목록을 먼저 확정하고, 그 결과물과 Git 이력을 별도로 검사해야 한다. 후보 목록은 [RELEASE_SOURCE_MANIFEST.md](RELEASE_SOURCE_MANIFEST.md)에 있다.

## 확인된 이식성 문제

| 영역 | 확인된 예 | 필요한 변경 |
| --- | --- | --- |
| 설치 사용자 | 이전 설치 스크립트가 사용한 개인 홈 디렉터리 | 배포 패키지의 설치 상태는 제품 전용 상태 경로에 기록 |
| 서버 식별 | `management-api/app/host.py`의 `home-server` | `GYULAB_SERVER_ID`·`GYULAB_SERVER_NAME`으로 API 서버 식별과 표시 이름을 분리함. 다른 배포 프로필 기본값은 보류 |
| 관리자 주소 | `management-api/deploy/gyulab-management-api.service`의 `admin.gyulab.internal` | 설치 설정에서 Origin·Nginx·DNS·인증서를 함께 생성 |
| 내부 DNS·PKI | `management-api/app/deployment_profiles.py`, `public_share.py`, DB 콘솔 링크와 검증 스크립트의 `gyulab.internal` | 내부 도메인 정책 확정 후 전체 경로 일관되게 설정 |
| 공개 포털 | API와 관리 대시보드에 고정된 포털 주소 | 설치별 호스트 설정이 API·관리 대시보드·Nginx에 전달됨 |
| 쇼케이스 | API와 관리 대시보드에 고정된 쇼케이스 주소 | 설치별 호스트를 사용함. 별도 쇼케이스 프런트엔드는 배포 패키지에서 제외됨 |
| DB 콘솔·공개 게이트웨이 | `console_access.py`, `workspace_console.py`, `public_share.py`의 고정 콘솔 도메인 | DB 콘솔 호스트 계산과 공개 호스트 예약은 설정에 연결됨. 게이트웨이 템플릿은 보류 |
| 사용자 안내 | `USER_GUIDE.md`의 개인 서버 및 Tailscale 주소 | 범용 가이드와 운영자별 설정 예시 분리 |

고정 문자열을 단순 치환하는 것으로 끝내면 안 된다. Origin 검사, TrustedHost, 쿠키, Nginx `server_name`, DNS, 인증서, 프런트엔드 링크가 같은 설정을 사용해야 한다.

## 계정과 비밀정보에 대한 현재 확인

- `management-api/app/cli.py`의 `create-admin`은 최초 관리자 이름과 이메일을 입력받고, 비밀번호는 `getpass`로 입력받는다. 기존 관리자가 있으면 재생성하지 않는다.
- `management-api/app/auth.py`는 비밀번호 해시를 저장하고 인증 DB를 기본 `/var/lib/gyulab-management/auth.db`에 둔다. 이 DB는 릴리스 대상이 아니다.
- `python scripts/audit_release_sources.py`로 압축 파일과 빌드 산출물을 제외한 텍스트 파일을 검사했다. 위치와 규칙 이름만 출력하며 값은 출력하지 않는다. 최근 검사에서 315개 텍스트 파일과 **13건의 검토 항목**(차단 규칙 3건, 검토 규칙 10건)이 보고됐다. 새 문서가 추가되면 검사 파일 수는 달라진다. `--strict`는 예상대로 실패한다. 이 결과는 비밀정보 부재를 증명하지 않는다. 다른 형식의 토큰, 압축 파일 내부, 로컬 이력은 아직 전수 확인하지 않았다.
- 주요 검토 위치: `frontend/src/features/servers/external-servers-section.tsx:321`(입력 placeholder), `management-api/tests/test_external_deploy.py:37`(테스트 상수), `management-api/deploy/slack_alerts_validate.py:44`(synthetic 웹훅), `management-api/tests/test_showcase.py:202`(URL 자격 증명 검사). 테스트나 예시 용도로 보이지만 실제 비밀값이 아님을 값 노출 없이 최종 검토해야 한다. 나머지 7건은 `project_transfer.py`와 Phase 9 DB 스크립트의 문자열이다.
- 최초 11건의 위치와 코드 문맥을 추가 확인했다. UI 항목은 입력 placeholder, 테스트 키 상수는 길이 82자의 짧은 예시, Slack 항목은 테스트용 경로 표시와 실행 시 생성되는 접미사, URL 항목은 잘못된 URL을 거부하는 테스트에 있다. 나머지 7건은 실행 시 비밀번호를 채우는 문자열 자리표시자다. 추가 2건도 URL 자격 증명 거부 테스트다. 후보 소스 안의 7건은 `scripts/release_finding_reviews.json`에 파일 해시와 검토 사유를 기록했다. 이 분류는 정적 코드 문맥 검토이며 최종 릴리스 검사를 대체하지 않는다. 전체 파일 감사 도구는 이를 자동 면제하지 않으므로 `--strict`는 계속 차단된다.
- GitHub 공개 전에는 최종 staging 파일에 대한 비밀정보 검사, 이력 검사, 아카이브 내용 확인, 사람이 수행하는 오탐/누락 검토가 필요하다. 실제 비밀값은 감사 문서나 로그에 복사하지 않는다. 발견 시 값은 기록하지 않고 위치·종류·교체 필요 여부만 기록한다.

## 공개 전 차단 항목

1. 정식 설치 소스와 파일 허용 목록을 확정하고 배포 아카이브·데이터를 분리한다.
2. 서버의 실제 구성과 이 폴더의 소스를 대조해 누락된 Core/인프라 파일을 확인한다.
3. 개인 호스트·도메인·사용자명 의존성을 설정 기반으로 바꾼다.
4. 새 Ubuntu 환경의 설치·재시도·실패 복구를 검증한다.
5. 최종 릴리스 내용과 Git 이력에 대한 비밀정보 검사를 마친다.

## Core 스크립트 출처 확인

- `phase9-work/scripts/`와 `phase9-closeout/scripts/`의 같은 이름 파일을 SHA-256으로 비교했다. 8개는 동일하고 9개는 다르며, closeout에만 3개가 있다.
- `phase9-closeout/baseline.json`의 17개 해시는 모두 `phase9-work/scripts/`와 일치한다. 따라서 로컬 파일 기준으로 closeout은 work를 기준으로 만든 후속 갱신 묶음이다. 이것만으로 현재 서버에 어떤 버전이 설치됐는지는 알 수 없다.
- `home-server`에 읽기 전용 SSH 접속은 가능했지만 `/srv/scripts/`는 일반 사용자에게 읽기 권한이 없었다. 비대화식 `sudo -n sha256sum`도 대화형 인증이 필요해 실행되지 않았다. 실서버 해시 대조는 보류한다. 비밀번호를 채팅이나 로그로 받지 않는다.

