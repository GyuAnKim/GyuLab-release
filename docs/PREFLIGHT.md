# 신규 설치 전 사전 점검

`installer/preflight.py`는 설치 전에 **읽기만 하는** 충돌 검사다. 패키지 설치, 계정 생성, Docker·Nginx·systemd 변경, 파일 삭제를 하지 않는다. 실제 GyuLab 설치기는 아직 구현되지 않았다.

설치할 Ubuntu 호스트에서 설정 JSON을 준비한 뒤 실행한다. 설정 형식은 `installer/example-config.json`을 참고한다. 이 JSON에 비밀번호·토큰·키를 넣지 않는다.

```sh
python3 -m installer.preflight installer/example-config.json
```

출력은 JSON이며 `status`가 `candidate` 또는 `blocked`다. `candidate`는 **검사한 충돌이 없다는 뜻**이다. 지원 Ubuntu 버전, 사양, DNS, TLS, 실제 서비스 설치가 검증됐다는 뜻은 아니다. 차단 시 종료 코드 2, 충돌이 없을 때 종료 코드 0이다.

## 현재 확인 항목

- `/etc/os-release`의 Ubuntu 식별 정보와 CPU 아키텍처를 보고한다. 구체적인 지원 버전·아키텍처 판정은 VM 검증 후 추가한다.
- GyuLab 전용 설정·서비스·데이터 경로가 이미 있으면 새 설치를 차단한다. 기존 데이터는 자동 삭제하거나 이전하지 않는다.
- `/proc/net/tcp`, `/proc/net/tcp6`에서 80, 443, 8001의 청취 상태를 확인한다. 개발자 포털을 켜면 18785, 쇼케이스를 켜면 18788도 확인한다. 포트 검사 자체를 수행할 수 없어도 차단한다.
- 루트 디스크 여유 공간과 도구 존재 여부를 보고한다. 또한 `/var/lib/gyulab`, `/var/lib/gyulab-management`, `/var/lib/docker`, `/srv/projects`, `/srv/backups`, `/opt/gyulab-management`가 현재 어느 기존 상위 경로의 파일시스템에 놓일지 `plannedStoragePaths`로 보고한다. 각 항목에는 검사한 상위 경로, 장치 ID, 전체·여유 용량이 있다. 최소 사양과 의존성 설치 정책은 아직 정하지 않았으므로 이것만으로 지원 판정을 내리지 않는다.
- `/srv/projects`, `/srv/scripts`, Nginx·BIND 경로가 이미 있는지 참고 정보로 표시한다. 후속 설치 단계에서 소유권과 설정을 별도로 검사해야 한다.

## 아직 검사하지 않는 항목

DNS 해석, 인증서 발급·신뢰, Tailscale 또는 터널 계정, DB 데이터의 호환성, Nginx 설정 문법, systemd 서비스 실행, 실제 백업·복구, 기존 Git 이력의 비밀정보는 이 도구의 범위 밖이다. TCP 검사도 현재 청취 중인 포트만 확인하므로 서비스 활성화 시 나중에 생길 충돌은 별도 검증이 필요하다.

저장 경로의 대상 디렉터리가 아직 없으면 가장 가까운 **현재 존재하는 상위 경로**의 파일시스템을 보고한다. 이후 별도 디스크를 마운트하면 결과가 달라질 수 있다. 현재 보관 정책은 `/`의 용량·여유 공간을 기준으로 판단하므로 `/srv` 또는 `/var/lib`가 별도 디스크인 새 설치는 `separateStoragePaths`와 차단 사유에 표시한다. 첫 보관 정책 DB는 디스크 크기에 따른 초기 한도를 사용하지만 기존 저장 정책을 자동 변경하지 않는다. 자세한 내용은 [STORAGE_CAPACITY.md](STORAGE_CAPACITY.md)를 참고한다.

이 도구의 `candidate` 결과를 `install.sh` 실행 허가나 공개 릴리스 통과로 간주하지 않는다. 설치 엔진은 자신의 별도 권한·잠금·백업 검사를 거쳐야 한다.
