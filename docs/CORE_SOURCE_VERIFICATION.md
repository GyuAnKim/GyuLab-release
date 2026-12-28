# Core 소스 대조

`scripts/core_source_inventory.py`는 고정된 Core 스크립트 이름 21개만 읽고 파일명·크기·권한·소유 UID·해시를 출력한다. 파일 내용, DB, 환경 변수, 키, 압축 파일은 수집하지 않는다. 설치하거나 서비스·프로비저닝 상태를 변경하지 않는다.

서버 운영자는 이 스크립트를 검토한 뒤 서버에서 실행할 수 있다. 읽기 권한이 부족하면 각 파일을 `unreadable-or-unsafe`로 보고한다. 일반 계정에서 파일을 읽을 수 없다면 서버 터미널에서 필요한 관리자 권한으로 실행한다. 비밀번호는 채팅이나 명령 인자에 넣지 않는다.

```sh
python3 core_source_inventory.py collect --directory /srv/scripts
```

출력 JSON을 안전하게 로컬 파일로 가져온 뒤 작업 폴더에서 비교한다.

```sh
python3 -m scripts.core_source_inventory compare SERVER_REPORT.json --candidate phase9-closeout/scripts
```

결과는 `identical`(바이트 일치), `line-endings-only`(CRLF/LF 차이만 있음), `different`(내용 차이), `unverified`(누락·읽기 실패)다. 모든 파일이 바이트 단위로 일치해야 종료 코드 0이며, 다른 경우 종료 코드 2다. 로컬에서 새로 수정한 파일이 서버와 다르거나 새 파일이 서버에 없는 것은 예상할 수 있지만 각각 검토해야 한다. 이 도구는 21개 외의 서버 파일이나 Nginx·DNS·PKI 구성의 누락을 판정하지 않는다.

해시가 일치해도 기능·보안·설치 검증이 완료되는 것은 아니다. 권한·UID는 보고만 하며 올바름을 자동 판정하지 않는다. 보고서는 수집 시점의 스냅샷이며 실행 중 파일 변경까지 방지하지 않는다. 최종 릴리스 게이트는 이 비교 결과만으로 자동 해제하지 않는다.

2026-12-27 실제 `home-server`의 `/srv/scripts` 보고서를 `phase9-closeout/scripts` 후보와 대조했다. 처음에는 21개 중 12개가 바이트 단위 일치, `database-manager.py` 1개는 줄바꿈만 다르고 7개는 내용이 달랐다. `gyulab_settings.py`는 서버에 없다. 서버 복사본 7개를 보호된 임시 폴더에서 비교했다. `create-project`, `delete-project`, `manage-project`, `project-registry.py`, `redeploy-project`, `restore-project.py`의 차이는 설치별 내부 도메인 처리다. `database_network.py`에는 서버에서 더 안전하게 서비스 부재와 실제 네트워크 endpoint를 처리하는 변경이 있었으며 로컬 후보에 반영했다. 재대조 결과는 13개 바이트 일치, 1개 줄바꿈 차이, 6개 의도된 내부 도메인 변경, 1개 새 설정 도우미 부재다. 이는 소스 차이의 원인을 설명하지만 새 설치 기능·보안 검증이나 Core 배포 승인까지 뜻하지 않는다. 서버 파일은 변경하지 않았다.
