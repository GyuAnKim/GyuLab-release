# GyuLab 릴리스 소스 후보 목록 (초안)

2026-12-27 갱신: 서버와 대조한 `phase9-closeout/scripts`의 고정 Core 21개를 후보 allowlist에 추가했다. `__pycache__`와 기존 서버 전용 배포 스크립트는 제외한다. Core에서 발견된 의심 위치 3건은 런타임 환경 변수 참조임을 확인하고 파일 해시와 함께 검토 기록에 남겼다. `scripts/stage_release_candidate.py`는 허용 파일만 새 검토 폴더에 복사하고 해시를 재검증한다. 실제 임시 staging에서 203개 후보 파일과 `NOT_A_RELEASE` 표식을 확인하고 폴더를 정리했다. 아래의 이전 파일 수와 Core 제외 설명은 이 갱신보다 오래된 상태다. 실제 설치 및 공개 승인까지 뜻하지 않는다.

현재 폴더의 모든 파일을 GitHub에 올리거나 설치 패키지에 넣는 것은 허용하지 않는다. 이 문서는 파일 그룹별 판단을 위한 **후보 목록**이며, 아직 공개용 allowlist를 확정한 것은 아니다. `scripts/release_source_inventory.py`에 API·프런트엔드·설치 준비 코드의 **좁은 후보 허용 목록**을 구현했다. Core·기존 서버 서비스 파일과 선택적 쇼케이스는 아직 이 목록에서 제외했다. 보류 항목이 해결되고 깨끗한 Ubuntu 설치가 통과해야 배포 패키지를 만든다.

## 후보 소스 검사

```sh
python3 -m scripts.release_source_inventory
python3 -m scripts.release_source_inventory --list
python3 -m scripts.release_source_inventory --strict
```

기본 출력은 파일 수·총 크기, 의심 위치, 누락·허용되지 않은 파일, 공개 차단 사유만 기록한다. `--list`는 후보 파일의 상대 경로·크기·SHA-256을 추가한다. **파일 내용이나 의심 값은 출력하지 않는다.** `--strict`는 미해결 항목이 있으면 실패한다. 최근 후보는 167개 파일로 분류됐고 허용 경로·형식 오류는 없다. 의심 위치 7건은 코드 문맥을 검토해 `scripts/release_finding_reviews.json`에 파일 SHA-256·탐지 위치·사유만 기록했다. 파일 내용이 바뀌거나 새 탐지가 생기면 검토 기록은 무효가 되어 다시 차단된다. Core·인프라·VM 검증 미완료 항목 때문에 릴리스 판정은 계속 차단된다. 파일 수는 작업이 진행되면 바뀐다.

이 도구는 후보 목록을 검사할 뿐 **staging 디렉터리나 공개용 압축 파일을 생성하지 않는다.** 검토가 끝나지 않은 항목을 우회해 복사하는 옵션도 없다. 문맥 검토는 실제 자격 증명 부재나 전체 파일·Git 이력의 안전을 증명하지 않는다. 모든 소스 후보가 이 목록에 있는 것은 아니므로 GitHub에 추가할 파일은 최종 공개 전 별도로 다시 검토한다. 전체 작업 폴더의 느슨한 파일 검사는 `scripts/audit_release_sources.py`를 계속 사용하며, 이 검사의 `--strict`는 여전히 차단된다.

Core 파일의 읽기 전용 대조 절차와 도구는 [CORE_SOURCE_VERIFICATION.md](CORE_SOURCE_VERIFICATION.md)에 있다. 실제 서버 보고서를 확보하기 전에는 Core 선택 보류를 유지한다.

## 소스 저장소 후보

| 파일 그룹 | 상태 | 선행 작업 |
| --- | --- | --- |
| `management-api/app/*.py`, `management-api/requirements.txt` | 포함 후보 | 호스트·Origin·도메인·경로 고정값 제거, 의존성 버전 정책 확정 |
| `management-api/tests/*.py` | 포함 후보 | 테스트 상수와 URL 검토, 이식성 테스트 추가 |
| `installer/render_config.py`, `installer/preflight.py`, `installer/templates/`, `installer/tests/`, `installer/example-config.json` | 포함 후보 | 설치별 공개 설정 생성과 읽기 전용 호스트 충돌 점검은 로컬 테스트 완료. 실제 시스템 설치 단계는 별도 구현 필요 |
| `frontend/src/`, `frontend/public/`, `frontend/index.html`, `frontend/package*.json`, `frontend/*config*`, `frontend/.oxlintrc.json` | 포함 후보 | 개인 도메인 링크와 표시 문자열 매개변수화 |
| `showcase/src/`, `showcase/public/`, `showcase/index.html`, `showcase/package*.json`, `showcase/*config*` | 선택 기능 소스 후보, 현재 허용 목록에서 제외 | 운영 사이트 브랜딩·샘플 링크·호스트명을 범용 설정으로 전환 |
| `management-api/deploy/*.service`, `*.timer`, `*.conf` | 템플릿 후보 | 설치자별 호스트·경로·네트워크 설정으로 생성하고 충돌 검사 |
| `phase9-closeout/scripts/`, `phase9-work/templates/fastapi/compose.yaml` | 보류 | closeout은 work의 후속 갱신 묶음임을 로컬 해시로 확인. 실제 서버의 현행 Core 파일과 대조해 정식 버전 선정. Core 셸 스크립트를 채택하면 `gyulab_settings.py`를 함께 배포 |
| `USER_GUIDE.md`, `management-api/*.md`, `frontend/*.md`, `showcase/README.md`, `docs/` | 문서 후보 | 개인 서버 예시와 범용 설치 안내 분리 |

## 설치 패키지에서 제외하거나 별도 검토할 자료

| 파일 그룹 | 처리 |
| --- | --- |
| 루트 및 `.storage-review/`의 배포 압축 파일 44개 | 제외. 필요하다면 내용은 별도로 검사하되 그대로 게시하지 않음 |
| `.storage-review/`의 상태·baseline 파일 | 제외. 현행 서버와 소스 비교에만 사용 |
| `memory-bank/` | 제품 파일에서 제외. 개인 작업 기록으로 취급 |
| `phase9-work/`와 `phase9-closeout/`의 설치·검증 스크립트 | 기존 서버 갱신 절차로 보류. 신규 설치기와 혼합하지 않음 |
| `management-api/deploy/*_update.py`, `*_validate.py`, 복구·진단 스크립트 | 전부 자동 포함하지 않음. 현행 운영에 필요한 부분만 정식 업데이트/진단 명령으로 재구성 |
| `frontend/dist/`, `showcase/dist/`, `node_modules/`, `__pycache__/`, `.vitest/`, `*.tsbuildinfo` | 소스 저장소에서 제외. 정식 빌드의 필요한 결과물은 검증된 릴리스 패키지에 별도 포함 |
| `.env`, DB·백업 파일, 실제 키·인증서·토큰, 설치된 서버 설정 | 항상 제외. 대상 서버의 보호된 경로에서 생성 또는 입력 |

## 공개 및 패키징 게이트

1. 소스 후보의 고정 도메인·사용자명·브랜딩을 이식 가능하게 바꾸고, Core 스크립트의 정식 버전을 확정한다.
2. 릴리스 소스와 빌드 산출물의 정확한 파일 allowlist를 만든다. 허용 목록에 없는 파일은 staging에 들어가지 않아야 한다.
3. `python scripts/audit_release_sources.py --strict`의 발견 항목을 검토한다. 예시·테스트 항목이라도 출처와 비실제 값 여부를 확인해 기록한다. 실제 자격 증명이면 교체하고 유출 범위를 평가한다.
4. 새 Git 저장소가 만들어지면 추가 예정 파일과 전체 Git 이력을 별도로 검사한다. 현재 폴더에는 `.git`이 없어 이력 검사는 불가능하다.
5. 배포 아카이브는 생성 후 내부 파일 목록과 비밀정보를 다시 검사한다. 44개 기존 아카이브는 배포 소스로 재사용하지 않는다.
6. 새 Ubuntu VM에서 문서만으로 설치·재시도·업데이트·복구를 통과한 뒤 릴리스한다.
