# 공개 로그에서 확인한 오프라인 탐지기의 범위

2026-12-24 · Windows, Python 3.12.16 · [기준 main ba371ca](https://github.com/treasonking/securityaiagent/commit/ba371caee4c82c4e4b4983321c1f30612a3f0ea0) · [집계 JSON](metrics.json)

세 규칙 모두 공개 자료에서 살펴본 사건의 일부만 설명할 수 있다. 포트스캔 3개 캡처와 정확히 연결된 레드팀 로그인 48건에서 각각 경보가 0건이었다. 분별 송신량을 패킷 시각으로 복원한 뒤에는 11건이 경보였다. 8건은 정상으로 표기된 흐름에서 발생했다. 서로 다른 단위의 수치를 합산하지 않았다.

## 무엇을 정답으로 썼나

| 규칙과 단위 | TP | FP | FN | TN | 채점에서 분리한 자료 |
|---|---:|---:|---:|---:|---|
| 명시적 거절로 포트스캔을 확인한 CTU 캡처 | 0 | 0 | 3 | 1 | 포트스캔 정답이 없는 악성코드 캡처 2개 |
| LANL 레드팀에 연결된 성공 이벤트 | 0 | 산출 불가 | 48 | 산출 불가 | 연결 실패 7키와 정답 미표기 성공 72,059건 |
| CTU 송신량 경보와 악성 라벨의 동시 발생, 장비·분 단위 대리 지표 | 3 | 8 | 1,396 | 70 | 보류 676분과 판정 가능한 혼합·미분류 4분 |

마지막 행은 해당 분에 포함된 관측의 라벨이 모두 Malicious 또는 모두 Benign일 때만 채점했다. **악성 흐름 1,396분에 경보가 없었다는 수치로 실제 송신량 급증이나 유출을 1,396번 놓쳤다고 판단할 수 없다.** 이 자료에는 급증 자체의 공격 정답이 없다. 정상 표기 구간 78분 중 8분(10.26%)에서 경보가 발생했다. 모두 같은 정상 캡처에서 나온 상관된 표본이다. 전체 모집단의 오탐률을 추정하기에는 부족하다.

### 포트 거절

[CTU-IDSEVAL-6 v1, Garcia·Valeros·Gomaa](https://zenodo.org/records/21027042)의 6개 Zeek 로그를 각각 격리했다. 실측 정상 트래픽, 악성코드 관측 및 의도적으로 실행한 포트스캔 캡처로 구성된다. 자료 설명의 286,704행 중 악성코드 2번 파일 끝의 빈 줄 2개를 빼면 286,702개 데이터 행이다. [Zeek 연결 상태 정의](https://docs.zeek.org/en/v4.0.9/scripts/base/protocols/conn/main.zeek.html)에 따라 TCP REJ만 거절의 대리 관측으로 사용했다. 방화벽의 실제 차단 결정은 기록되지 않았다.

| 스캔 캡처 | 명시적 거절 | 응답 없음 S0 | 같은 출발지 30초 내 거절 포트 최대 종류 |
|---|---:|---:|---:|
| 1 | 3 | 1,993 | 2 |
| 2 | 1 | 197 | 1 |
| 3 | 82 | 131,063 | 2 |

세 캡처 모두 3종에 도달하지 않았다. S0를 거절로 해석하면 무응답, 패킷 유실, 필터링을 구별할 수 없다. 정상 캡처는 최대 1종이다. 악성코드 2번은 992종으로 경보 1건이 있었지만 스캔 정답이 없어 채점에서 뺐다. 미응답까지 포함한 일반 스캔 탐지 성능이나 방화벽 정책 위반 여부는 확인하지 못했다.

### 실패 후 로그인 성공

[A. D. Kent, LANL Comprehensive, Multi-Source Cyber-Security Events (2015)](https://csr.lanl.gov/data/cyber1/)의 비식별 Windows 인증 로그와 레드팀 키를 [공개 미러](https://huggingface.co/datasets/Taqui/lanl-cyber-datasets/tree/26b44e74f7ee7fd76acd37c1bef97064a423c977/lanl-2015)에서 일부 읽었다. 원본 서비스의 절대 시각은 공개되지 않았다. 상대 초에 UTC epoch를 더해 간격만 보존했다. 웹 로그인 전체에 일반화할 수 없다. LANL은 성공 이력이 있는 사용자에 한해서 실패 이벤트를 제공한다.

- 레드팀 키가 가장 많은 정시 한 시간인 상대 초 `[766800, 770400)`을 선택했다. 앞 60초를 이력으로 넣었다. 알려진 사건을 많이 관측하기 위한 표본으로, 무작위 표본이 아니다.
- 준비 구간 포함 651,867행 중 목적 계정이 `U숫자@도메인`인 LogOn 73,653행을 사용했다. 준비 1,172건, 평가 실패 374건, 성공 72,107건이다. LogOff, 컴퓨터 계정 등 578,214행은 제외했다.
- 시각·사용자·출발 컴퓨터·목적 컴퓨터가 정확히 일치하고 두 사용자 필드가 일치한 성공만 양성으로 잡았다. 55개 키 중 48개가 연결됐다. 나머지 7개는 내려받은 인증 표본에서 해당 출발 사용자·출발 컴퓨터·목적 컴퓨터 조합을 찾지 못해 미탐에서 제외했다. 미표기 성공 72,059건에서 관측된 경보는 0건이나 확인된 정상 집단이 없으므로 FP와 TN은 산출하지 않았다.
- 47건은 직전 성공 이후 최근 60초에 선행 실패가 없었다. 나머지 1건도 3회 미만이었다. 성공마다 이력을 비우고 같은 초의 성공을 먼저 처리했다. 마지막 실패 후 10초 이내라는 조건까지 충족한 사건은 없었다. 선행 실패가 없는 침해에는 이 규칙을 적용하기 어렵다.

### 송신량과 시간 배정 문제

장비의 대리 키는 캡처별 발신 IP다. TCP/UDP 흐름 중 상대 응답이 있고 상태가 SF, S1, RSTO, RSTR인 흐름의 발신 IP 바이트를 썼다. 연결이 성립한 것으로 관측돼도 방화벽 허용 정책을 확정할 수 없다. 전체에서 REJ 10,976행, 송신량 9,065행을 사용했다. S0 160,189행, 기타 106,463행, 지속시간 누락 9행은 제외했다.

**발견한 문제**는 802개 흐름이 분 경계를 넘는다는 점이다. 최초 분석에서는 전체 바이트를 시작 분에 넣었다. 비교용으로 종료 분에도 배정해 보았다. 두 방법 모두 분별 양을 왜곡했다. 평가 변환기를 수정해 CTU가 함께 공개한 캡처에서 실제 송신 시각별로 나눴다. 원래 탐지기와 설정은 유지했다.

- 같은 방향의 프로토콜·양 끝 IP와 포트, 정확한 시작 시각으로 연결했다. 동시각은 캡처 순서를 유지한다. Zeek 발신 패킷 수만큼 읽어 바이트 합과 중복 사용 여부를 검사한다. 로그의 지속시간만으로 자르면 마지막 송신 패킷 일부가 누락된다.
- 9,065개 흐름이 모두 수와 합계 검사를 통과했다. 선택한 발신 패킷은 24,868개, IP 바이트 합계는 4,491,499다. 원본 본문은 해석하거나 출력하지 않는다. 이 변환은 지문을 고정한 자료의 Ethernet·IPv4/IPv6 헤더만 처리한다. 일반 PCAP 변환기나 실시간 수집 기능은 제공하지 않는다.
- 직전 4개 분 중 표본 3개 이상, 과거 평균의 3배 이상, 최소 100바이트라는 같은 기준을 썼다. 분마다 새로 더해 계산한 결과와 CLI 경보·보류 및 순서가 있는 근거 ID를 대조했다.

| 배정 방식 | 관측 분 | 경보 | 보류 | 악성만 있는 분 TP / FN | 정상만 있는 분 FP / TN |
|---|---:|---:|---:|---:|---:|
| 최초, 시작 분 | 1,846 | 4 | 432 | 1 / 1,391 | 3 / 15 |
| 비교, 종료 분 | 1,864 | 8 | 437 | 1 / 1,391 | 7 / 24 |
| 수정, 송신 패킷별 | 2,157 | 11 | 676 | 3 / 1,396 | 8 / 70 |

각 행은 관측·보류 분모가 달라 성능 개선률로 비교할 수 없다. 수정 집계에서 악성 라벨이 있어도 1,394분은 3배 미만, 2분은 최소 바이트 미만이었다. 보류 676분의 구성은 악성 586, 정상 88, 혼합·미분류 2다.

**실제 송신 시각으로 계산한 규칙의 급증 11분을 기준**으로 같은 캡처·장비·분을 대조하면 시간 배정에 따른 오류를 분리할 수 있다. 아래 표는 독립적인 공격 라벨 채점과 별개의 비교다.

| 배정 | 양쪽 모두 판정 가능 | TP | FP | FN | TN | 기준 급증 중 비교 쪽 보류 / 기록 없음 |
|---|---:|---:|---:|---:|---:|---:|
| 시작 분 | 1,414 | 4 | 0 | 1 | 1,409 | 4 / 2 |
| 종료 분 | 1,427 | 3 | 5 | 2 | 1,417 | 2 / 4 |

정상 라벨 경보 8건의 현재 송신량은 1,340~344,204바이트였고 과거 평균 대비 3.16~7.40배였다. 가장 작은 경보는 16개 흐름의 1,340바이트가 약 6.72배가 된 경우다. 가장 큰 두 경보는 각각 단일 흐름이 해당 분의 91% 이상을 차지했다. 낮은 기준선과 큰 정상 전송 모두 경보 원인이 될 수 있다.

실제 송신 시각으로 분할한 자료에서 CLI와 독립 계산은 판정 가능한 1,481분 모두 일치했다. 급증 11분, 경보 없음 1,470분이며 보류 676분도 일치했다. 실제 환경에 흐름 합계만 있다면 이 보정에 필요한 분별 송신 시각을 복원할 수 없다. 기간 내내 비슷하게 높은 송신량도 이 상대 증가 규칙의 탐지 범위 밖이다.

## 재현과 공개 범위

원본은 Git에 포함하지 않았다. 저장소 루트의 새 `verification_tmp/raw`에 한 번 준비한다. 아래 네 번의 다운로드와 로컬 분석을 분리했다. LANL 미러는 지정된 리비전에 고정했다. 서버가 HTTP Range를 지원해야 하며 응답 크기와 해시가 달라지면 분석을 중단한다.

```powershell
New-Item -ItemType Directory -Force verification_tmp/raw | Out-Null
curl.exe -fsSL 'https://zenodo.org/records/21027042/files/zeek.zip?download=1' -o verification_tmp/raw/zeek.zip
curl.exe -fsSL 'https://zenodo.org/records/21027042/files/pcap.zip?download=1' -o verification_tmp/raw/pcap.zip
$lanl = 'https://huggingface.co/datasets/Taqui/lanl-cyber-datasets/resolve/26b44e74f7ee7fd76acd37c1bef97064a423c977/lanl-2015'
curl.exe -fsSL "$lanl/redteam.txt.gz" -o verification_tmp/raw/redteam.txt.gz
curl.exe -fsSL --range 10194000000-10269999999 --max-filesize 76000000 "$lanl/auth.txt" -o verification_tmp/raw/auth.part
```

인증 파일은 HTTP 206, 76,000,000바이트였다. 양끝의 잘릴 수 있는 행을 버리고 분석 구간 양쪽의 시각을 확인한다. Zeek·PCAP ZIP은 Zenodo 배포 페이지의 MD5도 일치했다. [고정값과 변환](../../validation/public_logs.py), [송신 시각 복원](../../validation/ctu_minutes.py), [독립 계산과 채점](../../validation/public_log_scoring.py)을 분리했다.

```powershell
.\.venv\Scripts\python.exe -X utf8 -S -m scripts.evaluate_public_logs --data-dir verification_tmp/raw --output verification_tmp/public-final.json
.\.venv\Scripts\python.exe -m pytest -p no:cacheprovider -o addopts="" -q tests/test_offline_detection.py tests/test_offline_detection_independent.py tests/test_offline_detection_same_time.py tests/test_offline_detection_review.py tests/test_offline_detection_public_logs.py --tb=short
npm --prefix frontend run build
```

실행 시 분리한 worktree에서 상위 저장소의 `..\..\.venv\Scripts\python.exe`를 사용했다. 위 예시는 단일 체크아웃 기준이다. 새 출력 파일을 지정해야 한다. 탐지기 Python 파일과 설정은 LF 정규화 후, 공개 자료 네 파일은 원본 바이트로 SHA-256을 확인한다. 평가 프로그램은 임시 디렉터리 안에서 실제 `python -X utf8 -S -m offline_detection`을 호출한다. 입력·중간 보고서는 실행 후 제거한다. 분류 라벨·원본 사용자·IP·캡처 본문을 CLI에 전달하지 않는다.

- 최초의 시작·종료 분별 집계와 인증 결과는 시간 보정 추가 후에도 동일했다. 최종 집계 JSON은 재검증에서 SHA-256 `dc186157118bf517816a0bd67e573187c7760bd8615f4287c59e0d038b0e4e6f`로 일치했다(LF).
- 신규 회귀 첫 실행은 9개 통과, 1개 실패였다. 직전 분의 40바이트를 기대값에서 빠뜨렸다. 과거 합계 100 + 100 + 140에 표본 3개이므로 3배 경계는 340이다. 330에서 경보 없음과 340에서 경보 발생을 모두 검사한다. 규칙 설정 변경은 없다.
- 수정 후 탐지기 관련 테스트 50개와 하위 검사 8개 통과, 실패 0개. 이전 독립 합성 30사례도 이 회귀에 포함했다. 프런트엔드 파일이 같은 원래 작업 폴더에서 production build가 통과했다.

### 저장소 전체 회귀

Windows 샌드박스에서 `asyncio` 내부 소켓 생성이 멈춰 빈 루프에서도 재현했다. 로컬 소켓을 허용한 환경에서는 기본 pytest 임시 폴더 접근이 거절돼 전용 새 폴더로 분리했다. 아래 명령은 실행한 것과 같은 옵션으로 새 작업 폴더를 사용한다.

```powershell
$tmpRoot = Join-Path ([IO.Path]::GetTempPath()) ('securityai-publiclogs-' + [guid]::NewGuid().ToString('N'))
.\.venv\Scripts\python.exe -X utf8 -m pytest --basetemp "$tmpRoot" -p no:cacheprovider -o addopts="" -q --tb=short --junitxml=verification_tmp/pytest-isolated.xml
```

전체 실행은 **1,026개 통과, 2개 실패**(하위 검사 8개 통과, 경고 40개, 종료 코드 1)였다. 실패한 두 항목만 새 임시 폴더에 격리해 함께 실행하면 2개 모두 통과했다(종료 코드 0). 두 결과를 합쳐 전체 통과로 세지 않았다.

| 기존 테스트 | 전체 실행 관측 | 격리 실행 |
|---|---|---|
| `test_real_tcp_peer_mismatch_seam_prevents_tls_and_http` | HTTP 수신 0건. TCP 수락 계수가 기대 1건, 관측 0건 | 통과 |
| `test_timeout_cancel_stops_further_target_calls[http_timeout]` | 50ms 제한에서 요청 수가 기대 7회, 관측 3회 | 통과 |

기준 커밋 대비 해당 테스트와 기존 통신·검사 코드는 동일했다. 실행 시점이나 부하에 민감할 가능성이 있으나 원인은 확정하지 못했다. 이번 오프라인 평가에서 기존 네트워크 테스트나 제한 시간을 수정하지 않았다.
