# RC1 배포 후보와 기존 설치 전환

## 검토할 파일

- 실행 소스 `4c62ab30aeea9d9a51a14eaff88dfbe5eabcb405`, Git tree `6847ceae2d333249111e6055ed34bc25c0e95008`
- Windows x64용 `SecurityAI-RC1-4c62ab30aeea.zip`, 30,925,584바이트
- 로컬에서 검증한 압축본의 SHA-256은 `c92eb58aff8d91133cb0b1f92e7dd713187c3e145bce52c736dad438e99b2bcf`입니다. 파일 시각 등에 따라 재생성한 ZIP은 달라질 수 있습니다. 내부 `SHA256.json`은 무결성 대조용이며 서명은 아닙니다.

압축 파일이 있는 폴더에서 다음을 실행해 값이 일치하는지 먼저 확인합니다.

```powershell
Get-FileHash -Algorithm SHA256 -LiteralPath .\SecurityAI-RC1-4c62ab30aeea.zip
```

[별도 체험판](securityai_rc1_user_guide_ko.md)은 빈 경로에서 시작합니다. 압축을 풀면 `Start-RC1.cmd --prepare`로 실행 전 준비만 할 수 있습니다. 설치 시 Windows Python Launcher에 등록된 3.12를 우선 확인합니다. 이 PC처럼 등록이 없을 때는 현재 사용자에게 설치된 Codex Python 3.12 경로를 확인합니다. 둘 다 없으면 Tk와 Windows Launcher를 포함한 공식 64비트 Python 3.12가 필요합니다. 프로그램과 데이터 저장 위치를 섞지 마세요.

## 기존 바로가기 전환을 추후 승인한 경우에만

이번 검증에서는 아래 동작을 임시 설치에 한정했습니다. ZIP을 풀어 기존 설치에 덮어쓰지 마세요. 기존 설치는 `%USERPROFILE%\.securityai\offline-logs`와 Windows 바탕화면의 `SecurityLab - 오프라인 로그 분석.lnk`를 사용하는 구조여야 합니다. 업데이트에는 이 브랜치의 Git 작업본, Python 3.12와 pywin32, Node/npm, 잠금 파일에 맞는 패키지 또는 로컬 캐시가 필요합니다. 관리자 권한은 필요하지 않습니다.

**미리보기**를 먼저 합니다. 이 저장소의 RC1 작업 트리 루트에서 설치 도구가 있는 가상환경으로 실행합니다. 별도 체험판의 `.venv`도 사용할 수 있습니다. 예시는 작업 트리 루트에 가상환경을 둔 경우입니다.

```powershell
$python = '.\.venv\Scripts\python.exe'
$target = '4c62ab30aeea9d9a51a14eaff88dfbe5eabcb405'
& $python -m scripts.update_desktop --commit $target
```

출력한 기존 릴리스 폴더명과 SHA, 코드 차이를 검토하고 저장하지 않은 작업을 끝낸 뒤 서버를 종료합니다. 원래 폴더명을 보관합니다. 아래 명령은 실제 바로가기를 바꾸므로 승인한 경우에만 실행합니다.

```powershell
$old = Read-Host '미리보기에서 확인한 현재 릴리스 폴더명'
& $python -m scripts.update_desktop --commit $target --expected-release $old --apply
```

패키지를 별도 캐시로 제한할 때는 `--wheels`로 준비한 wheel 폴더를 전달하고 npm 캐시를 준비한 뒤 현재 셸에 `$env:npm_config_offline='true'`를 지정합니다. 배포 도구는 포트와 잠금을 확보하고 DB·바로가기와 존재하는 설정 파일을 `backups\switch-…` 아래에 보관합니다. `investigation.dpapi`는 암호화 상태로 유지합니다. 백업도 비공개로 보호하세요. 새 릴리스에서 DB 사본을 열어 health와 UI를 확인하고 바로가기를 전환합니다. 기존 릴리스는 남습니다.

전환 후 버전과 로그인, 기존 분석 이력·사건 메모·로그 출처·모델 설정을 직접 대조합니다. 예상 버전 불일치, 포트 점유, 비정상 경로, 잠금이 있으면 상태를 먼저 확인합니다. 다른 프로그램을 종료하거나 잠금을 임의로 지우지 마세요.

## 복구

전환 직후 검증이 실패하면 설치 도구가 기존 바로가기를 복구합니다. 이후 문제가 생겼다면 서버를 종료하고 실제 바로가기의 작업 폴더와 백업의 `previous.lnk`를 대조합니다. 현재 폴더명은 임의 접미사를 포함합니다. 이전에 보관한 `$old`를 사용합니다.

```powershell
& $python -m scripts.update_desktop --rollback $old
$current = Read-Host '위에 표시된 현재 릴리스 폴더명'
& $python -m scripts.update_desktop --rollback $old --expected-release $current --apply
```

롤백은 바로가기 대상을 바꿉니다. 새 실행 후의 DB를 과거 파일로 되감거나 두 DB를 병합하지 않습니다. DB 손상 시에는 서버를 멈춘 상태로 현행 폴더 전체를 별도 보존하고, 해당 백업의 `history.sqlite3`을 빈 격리 폴더에 복제하여 무결성과 이력을 확인하세요. 이전 WAL/SHM과 섞지 마세요. 모델 설정 복원이 필요하면 같은 시점의 `models.json`과 `investigation.dpapi`를 같은 Windows 사용자로 복제·확인합니다. 실제 데이터 교체는 새 기록 손실 가능성을 검토하고 별도로 승인한 경우에 한합니다.

## 빌드 재현

검토된 소스와 잠금 파일 기준의 wheel 폴더로 별도 후보를 만듭니다. 새 출력 경로를 사용합니다. 검증한 ZIP은 Git에 포함하지 않습니다.

```powershell
$wheels = Read-Host 'Windows CPython 3.12 wheel 폴더'
& $python -m scripts.build_rc1 --commit $target --wheels $wheels --output .\candidate.zip
```
