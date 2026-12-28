# 초기 사이트 설정 수집

`installer.setup_config`는 새 설치의 **공개 사이트 설정**만 묻는다. 내부 도메인, 관리자 호스트 레이블, 서버 식별자·표시 이름, 선택적 개발자 포털·쇼케이스 호스트를 입력받는다. 비밀번호, 관리자 이메일, 토큰, 키는 입력받거나 JSON에 기록하지 않는다.

```sh
python3 -m installer.setup_config /tmp/gyulab-site.json
python3 -m installer.preflight /tmp/gyulab-site.json
python3 installer/render_config.py /tmp/gyulab-site.json /tmp/gyulab-rendered
```

출력 파일의 상위 디렉터리는 이미 존재해야 한다. 기존 파일을 덮어쓰지 않고, 설정 파일을 소스 폴더 안에 쓰지 않는다. 새 Ubuntu 설치기에서 보호된 설치별 경로로 옮기는 단계는 아직 구현되지 않았다. 예시의 `/tmp` 파일은 시험용이며 실제 계정·키를 기록하지 않는다.

설치 설정을 만든 뒤에는 기존 `management-api/app/cli.py`의 `create-admin`이 이름·이메일과 비표시 비밀번호를 받는 흐름을 설치기에 연결해야 한다. 첫 로그인 MFA 등록 완료 검증도 남아 있다. 현재 설정 수집 명령만 실행해서 GyuLab이 설치되지는 않는다.
