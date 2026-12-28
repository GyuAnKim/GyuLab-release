# 설치별 호스트 설정

2026-12-27 갱신: 통합 배포 이력에서 비어 있는 사설 대상 이름은 설치별 `GYULAB_SERVER_ID`로 표시하고, 프로필 이름은 `GYULAB_SERVER_NAME`을 사용한다. 새 DB의 대상 이름 기본값도 빈 값으로 변경했다. 기존 행에 저장된 `home-server` 값은 자동으로 바꾸지 않으므로 기존 서버 이력은 보존된다.

관리 API와 worker는 설치별 호스트 설정을 `management-api/app/platform_config.py`에서 읽는다. 설치기는 systemd 환경 변수, Nginx·DNS·TLS 구성, 브라우저 설정을 같은 입력에서 생성한다.

| 환경 변수 | 변수가 없을 때 | 새 설치에서의 처리 |
| --- | --- | --- |
| `GYULAB_DEVELOPER_HOST` | 빈 값 | 개발자 포털 사용 시 설치자 호스트, 사용하지 않으면 빈 값 |
| `GYULAB_SHOWCASE_HOST` | 빈 값 | 쇼케이스 사용 시 설치자 호스트, 사용하지 않으면 빈 값 |
| `GYULAB_CONSOLE_DOMAIN` | `GYULAB_INTERNAL_DOMAIN`과 동일 | DB 콘솔용 `db-<project-id>-<engine>.<domain>`의 도메인. 내부 DNS 사용 가능 여부 확인 필요 |
| `GYULAB_INTERNAL_DOMAIN` | `gyulab.internal` | 프로젝트·내부 환경에 사용할 설치별 사설 도메인 |
| `GYULAB_ORIGIN` | `https://admin.<내부 도메인>` | 사설 관리자 주소와 일치하게 설정 |
| `GYULAB_SERVER_ID` | `home-server` | 설치자가 정한 서버 식별자. 기존 서버에서는 현재 값 유지 |
| `GYULAB_SERVER_NAME` | 빈 값(OS 호스트명 표시) | 설치자가 정한 서버 표시 이름 |

개발자 포털과 쇼케이스의 **외부 호스트 연결**은 빈 값으로 비활성화할 수 있다. 호스트 값은 DNS 호스트명 형식이어야 하며 포털·쇼케이스가 같은 호스트이거나 DB 콘솔 호스트와 충돌하면 API가 시작을 거부한다. 이 값은 **관리 API와 root worker에 동일하게** 전달해야 한다. worker가 DB 콘솔 호스트를 만들고 API가 그 호스트의 요청을 검증하기 때문이다.

관리 대시보드 정적 빌드는 `/gyulab-config.js`를 로드한다. `installer/render_config.py`는 설치별 공개 설정 파일, API·worker용 systemd 기본 유닛과 drop-in 및 Core 스크립트용 `etc/gyulab/site.json`을 **새 staging 디렉터리**에 생성한다. `site.json`에는 비밀 정보 없이 `internalDomain`만 담는다. 입력 예시는 `installer/example-config.json`에 있다. 입력 JSON에 비밀번호·토큰 등 정의되지 않은 필드를 넣으면 거부한다.

첫 사설 설치 설정에서는 `adminHost`가 `internalDomain`의 바로 아래 한 단계 호스트여야 하고, `consoleDomain`은 `internalDomain`과 같아야 한다. 예시의 `admin.lab.internal`과 `lab.internal`처럼 설정하면 내부 인증서의 `lab.internal` 및 `*.lab.internal` 이름으로 관리자·프로젝트·DB 콘솔 호스트를 다룰 수 있다. 이 범위를 벗어나는 별도 도메인은 현재 설치 설정 생성기가 거부한다. 선택적 개발자 포털·쇼케이스의 외부 호스트는 별도의 DNS·TLS 절차가 필요하다.

```sh
python3 installer/render_config.py installer/example-config.json /tmp/gyulab-rendered
```

이 명령은 파일만 생성한다. `/tmp/gyulab-rendered`는 실행 전에 존재하지 않아야 하며, 명령이 서비스·DNS·Nginx·사용자 데이터를 변경하지 않는다. 생성된 프런트엔드 파일은 아래 형태다. 이 파일에는 비밀번호·토큰·키를 절대 넣지 않는다.

```js
window.__GYULAB_SITE_CONFIG__ = {
  internalDomain: 'lab.internal',
  developerHost: '',
  showcaseHost: '',
  homeLabel: '',
  homeUrl: '',
}
```

포털이나 쇼케이스를 활성화할 때만 설치자의 호스트를 채운다. 생성기는 해당 호스트가 있을 때만 loopback Nginx 사이트 설정을 출력한다. 사설 관리자 사이트와 DB 콘솔 사이트는 항상 별도 파일로 생성하며 기존 `snippets/gyulab-ssl.conf` 경로를 참조한다. 이는 서버 키·인증서 설치를 전제로 한 템플릿이다. 실제 서버에 설치하거나 공개 터널에 연결하는 작업은 아직 구현되지 않았다. 브라우저 설정은 잘못된 호스트나 인증 정보가 포함된 홈 링크를 표시하지 않는다. 설정 파일은 업데이트 뒤에도 유지되는 설치별 파일로 관리하고 Nginx에서 캐시하지 않도록 제공해야 한다.

생성기는 `pki/internal-leaf.ext.cnf`에 내부 인증서용 SAN과 CRL 주소를, `network/private-dns-plan.json`에 필요한 내부 DNS 이름을 기록한다. 둘 다 **비밀키나 인증서가 아닌 공개 설정 자료**다. `privateAddress`에 RFC1918 IPv4 주소를 지정하면 `network/private-zone.db`와 `network/named.conf.gyulab`도 생성한다. zone에는 내부 도메인 apex, `ns1`, 와일드카드 A 레코드가 들어간다. 이 파일은 아직 BIND에 설치되지 않으며 DNS 서버 구축·클라이언트 DNS 연결·신뢰 배포도 미구현이다. IP의 안정성과 해당 서버 소유 여부는 설치자가 확인해야 한다.

`python3 -m installer.generate_pki SETTINGS.json NEW_OUTPUT_DIRECTORY`는 소스 밖의 새 보호 디렉터리에 설치별 Root CA와 내부 서버 인증서를 생성한다. 이미 있는 출력 폴더는 거부하며 비밀키 내용을 출력하지 않는다. WSL 테스트에서 CA 서명, 관리자·DB 콘솔 호스트명, 디렉터리와 키 권한을 확인했다. 이 파일을 실제 서버에 설치하거나 CA를 클라이언트에 신뢰시키는 단계, CRL 발행·갱신·폐기, 키 보관·백업 및 인증서 자동 갱신은 아직 없다. 생성된 인증서를 운영용으로 사용하면 안 된다.

## 아직 남은 연결 작업

- 현재 운영용 Nginx 사이트 파일과 설치·갱신 스크립트에는 개인 호스트가 남아 있다. 새 systemd 기본 유닛과 생성된 staging 파일을 충돌 검사·백업 후 실제 위치에 설치하는 단계가 필요하다.
- 관리 API의 내부 도메인, Git webhook URL, 프런트엔드 내부 링크 및 `phase9-closeout/scripts/`의 프로젝트 등록·복구·생성·삭제·재배포·관리 스크립트는 설치 설정을 읽는다. Core는 `/etc/gyulab/site.json`이 없는 기존 설치에서 `gyulab.internal`을 사용한다. `gyulab_settings.py`는 Core 셸 스크립트와 함께 `/srv/scripts/`에 배포해야 한다. 이 파일과 API·worker 환경 변수는 같은 렌더 결과에서 배포해야 한다.
- 내부 도메인은 프로젝트와 인증서가 만들어진 뒤 임의로 바꾸면 안 된다. 도메인 변경에는 기존 프로젝트 주소, DNS, 인증서, Nginx, 백업·복구 메타데이터를 함께 이전하는 절차가 필요하다.
- 인증서 발급·검증, 실제 내부 DNS zone과 Nginx 설정의 설치, 프로젝트별 사이트 생성 경로는 아직 완성되지 않았다. 따라서 사용자 지정 내부 도메인으로 새 설치가 동작한다고 볼 수 없다.
- 별도 `showcase/` 정적 사이트의 메타 태그와 데모 데이터는 설치 패키지에 포함되지 않는다.
- 이전 수동 설치에서 선택 사이트를 사용 중이면 업데이트 전에 현재 주소를 관리 API·worker의 환경 변수와 브라우저 설정에 명시한다.

생성된 사설 관리자·DB 콘솔 설정은 WSL의 기존 `nginx:alpine` 이미지를 써서 임시 인증서로 `python3 -m installer.verify_nginx installer/example-config.json`을 실행했고 문법 검사를 통과했다. 이는 실제 인증서·호스트 Nginx·systemd 로드·DNS·TLS·공개 터널 연동 검증이 아니다. 실제 서버 배포, 선택 기능 활성화, 깨끗한 Ubuntu 설치도 수행하지 않았다.
