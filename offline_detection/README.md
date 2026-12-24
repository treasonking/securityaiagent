# 오프라인 모의훈련 로그 분석

저장소 루트에서 실행한다. Python 3.11 이상과 표준 라이브러리만 사용한다. 아래 명령의 `-S`는 설치된 외부 패키지 로딩을 생략한다. 다른 Python 환경에서는 실행 파일 부분을 해당 환경의 `python`으로 바꾼다.

```powershell
.\.venv\Scripts\python.exe -X utf8 -S -m offline_detection --input offline_detection/samples/exercise.jsonl --config offline_detection/rules.json --output verification_tmp/offline_detection.json
.\.venv\Scripts\python.exe -X utf8 -S -m offline_detection --input offline_detection/samples/normal.jsonl --config offline_detection/rules.json --output verification_tmp/offline_detection_normal.json
.\.venv\Scripts\python.exe -X utf8 -S -m unittest discover -s tests -p "test_offline_detection*.py" -v
```

## 독립 합성 30사례 평가

PR #13의 `eb30a1fbbc52ab59d80d742e5b4ba44b97b5083a`와 기본 설정이 평가 기준이다. [독립 로그 122행](../validation/offline_detection/events.jsonl)과 [사례별 기대 판정·이유·근거 ID](../validation/offline_detection/expectations.json)는 첫 분석 전에 커밋 `9ba08f1`로 고정했다. [최초 성적과 사례별 비교](../reports/offline_detection_evaluation_20261224/README.md)는 보존한다.

```powershell
.\.venv\Scripts\python.exe -X utf8 -S -m scripts.evaluate_offline_detection --output-dir verification_tmp/independent30
```

평가 명령은 로그와 기대값, 기본 설정의 해시를 확인하고 별도 프로세스로 실제 분석 CLI를 실행한다. 탐지기에는 로그와 설정만 전달한다. 새 디렉터리에 원본 분석 보고서 `report.json`, 사례별 채점 기록 `evaluation.json`, 요약 `README.md`를 쓴다. 기존 디렉터리는 덮어쓰지 않으므로 반복할 때는 새 이름을 지정한다. 종료 코드 0은 모두 일치, 1은 판정 또는 근거 불일치, 2는 입력·실행 오류다.

한 사례당 한 번 채점한다. 송신량은 `focus` 이벤트가 속한 현재 구간을 기준으로 보류를 평가한다. 초기 기준선 수집과 다른 장비의 보류는 제외한다. 기대 또는 실제가 보류인 사례는 TP·FP·FN·TN에서 분리한다. 정밀도는 TP/(TP+FP), 재현율은 TP/(TP+FN), 보류 일치율은 보류 일치 수를 기대 보류 수로 나눈 값이다. 분모가 0이면 산출 불가다. 판정과 별개로 규칙·대상·근거 ID 순서가 다르거나 같은 사례에서 여러 번 감지돼도 불일치로 기록한다.

## 공개 기록 재생

[CTU·LANL 평가와 원본 준비 방법](../reports/offline_public_logs_20261224/README.md)에서 지정한 네 파일을 준비한 뒤 실행한다. 네트워크 접속 없이 기준 버전의 CLI를 호출하며, 원본 식별자나 패킷을 보고서에 쓰지 않는다.

```powershell
.\.venv\Scripts\python.exe -X utf8 -S -m scripts.evaluate_public_logs --data-dir verification_tmp/raw --output verification_tmp/public-final.json
```

알려진 사건의 탐지 여부, 실제 송신 시각에 따른 집계 차이, 규칙 구현의 정확성은 각각 따로 읽는다. 미표기 로그인은 정상으로 세지 않으며, 악성 흐름 라벨만으로 송신량 급증이나 정보 유출을 확정할 수 없다.

## 저장된 경보와 보류 조회

위 예제와 독립 평가를 실행한 다음, 저장된 보고서의 경보와 판정 보류를 각각 **1번부터** 선택한다. 다음 명령은 순서대로 송신량 경보 한 건, 기준선이 부족한 장비 한 건, 경보가 없는 정상 샘플을 확인한다.

```powershell
.\.venv\Scripts\python.exe -X utf8 -S -m offline_detection --report verification_tmp/independent30/report.json --alert 11
.\.venv\Scripts\python.exe -X utf8 -S -m offline_detection --report verification_tmp/independent30/report.json --deferred 34
.\.venv\Scripts\python.exe -X utf8 -S -m offline_detection --report verification_tmp/offline_detection_normal.json
```

번호를 생략하면 첫 경보를 표시한다. 경보가 없으면 보류 건수와 확인 방법을 안내한다. 없는 번호·잘못된 형식은 이유를 출력하고 종료 코드 2를 반환한다. 같은 명령에서 `--alert`와 `--deferred`를 함께 지정할 수 없다.

조회는 원본 로그 없이 저장된 관측과 당시 설정을 읽으며 파일을 수정하거나 재분석하지 않는다. 근거 ID는 순서대로 세어 총수와 앞 20개만 출력한다. 큰 ID 배열도 한 번에 메모리에 올리지 않는다. 파일 끝까지 읽어 항목 수를 확인하므로 큰 보고서일수록 조회 시간이 늘어난다. 저장 파일의 진위나 원본 이벤트의 무결성까지 보증하는 기능은 아니다.

## 입력 형식

UTF-8 JSONL의 한 줄이 한 이벤트다. 아래 두 예시의 모든 필드는 해당 유형에서 필수다. 전체 파일에서 `id`는 고유한 문자열이고, `time`은 초 단위 ISO 8601 시각에 `Z` 또는 `±HH:MM`을 붙인다. 소수점 아래 6자리까지 허용한다.

```jsonl
{"id":"fw-01","time":"2026-01-01T18:00:00+09:00","type":"firewall","device":"lab-a","src_ip":"192.0.2.10","dst_port":443,"action":"allow","bytes_sent":100}
{"id":"web-01","time":"2026-01-01T09:00:05Z","type":"auth","account":"demo","result":"failure"}
```

방화벽은 송신 장비 식별자, 출발지 IPv4·IPv6, 목적지 포트(1~65535), `allow` 또는 `deny`, 해당 흐름의 송신 바이트 수(0 이상 정수)를 쓴다. 인증 로그는 계정명과 `failure` 또는 `success`를 쓴다. 같은 ID와 같은 분석 필드는 처음 한 건만 사용한다. 값이 충돌하는 ID의 유효 행은 모두 제외한다.

## 판정과 근거

[규칙 설정](rules.json)의 기본값이다. UTC 시각순으로 정렬한다. 같은 시각의 로그인 성공을 실패보다 먼저 처리하며 나머지 동률은 ID순이다.

| 규칙 ID | 경보 조건 | 혼합 샘플의 근거 ID |
|---|---|---|
| `denied_ports` | 같은 출발지 IP의 최근 30초(경계 포함) 거절 포트가 3종에 도달할 때 한 번. 3종 미만으로 줄었다가 다시 도달하면 새 경보 | D1, D2, D3 |
| `login_after_failures` | 같은 계정이 직전 60초 안에 3번 이상 실패하고 마지막 실패 후 10초 이내에 성공. 두 상한을 포함하며 성공마다 실패 이력을 비운다 | L1, L2, L3, L4 |
| `outbound_spike` | 장비별 허용 흐름을 UTC 기준 60초 구간으로 합산한다. 현재 합계가 과거 평균의 3배 이상이면서 100바이트 이상이면 경보 | 과거 B1~B4 평균 100바이트, 현재 B5·B6 합계 350바이트 |

송신량은 Unix 기준 시각에 맞춘 각 구간의 시작을 포함하고 끝은 다음 구간에 넣는다. 직전 4개 구간 중 기록이 있는 표본이 3개 미만이면 **판정 보류**다. 명시적인 0바이트는 표본에 넣고 빈 구간은 건너뛴다. 현재 구간은 비교 후 이력에 추가한다. 파일 간 이력은 이어받지 않는다.

CLI는 JSONL을 한 줄씩 검증해 최대 100행씩 실행별 임시 SQLite에 넣고 전체 ID 충돌을 확인한다. UTC 시각은 정수 마이크로초로 저장한다. 출발지·계정·장비별로 정렬된 이벤트를 처리하며 현재 시간 창의 앞뒤를 최대 2,048건씩 메모리에 두고 중간 묶음은 디스크에 저장한다. 경보가 발생하면 근거 ID를 당시 순서대로 보존하고 큰 배열은 나누어 출력한다. 송신량의 현재 구간은 같은 근거의 시작 위치를 이용해 복원한다.

정렬·중복 검사·근거 보관에는 임시 디스크 공간이 필요하다. 분석이 끝나면 임시 DB를 닫고 삭제한다. 메모리 사용량은 개별 행과 ID 길이, 포트 종류 수, 설정한 과거 구간 수에 따라 달라진다. Python의 `analyze()`는 최종 보고서 전체를 사전으로 반환하므로 큰 보고서에는 CLI를 권장한다.

혼합 18행은 경보 3건, 정상 8행은 0건이며 두 파일 모두 초기 보류 3건이다. 보고서의 `alerts`와 `deferred`에서 UTC 근거 범위(`start`, `end`), 원본 `event_ids`, 실제 값(`observed`), 적용 기준(`criteria`)을 확인한다. 송신량의 `current_event_ids`는 현재 구간만 가리킨다.

잘못된 행은 표준 오류와 보고서 `errors`에 줄 번호·사유를 남기며 `summary.excluded`에 집계한다. 보고서를 저장하면 종료 코드 0, 설정·파일 오류는 2다. 재실행하면 같은 경로의 보고서를 교체한다.

## 독립 합성 검증과 부하 측정

```powershell
.\.venv\Scripts\python.exe -X utf8 -S tests/test_offline_detection_independent.py
.\.venv\Scripts\python.exe -X utf8 -S -m scripts.benchmark_offline_detection
.\.venv\Scripts\python.exe -X utf8 -S -m scripts.benchmark_offline_detection --rows 1000000 --repeats 3 --orders ordered shuffled
```

첫 명령은 기본 규칙으로 30개 시나리오를 20회씩 변형한 2,340행을 평가한다. 경보는 규칙과 근거 ID 순서가 모두 일치해야 한다. 입력을 섞은 순서와 그 역순의 보고서 전체를 비교한다. `held`는 각 사례의 마지막 관측에 대한 보류 수이며, 초기 기준선 수집 중의 중간 보류는 집계에서 뺀다.

두 번째 명령은 분당 1,000행씩 생성하고 10분마다 세 규칙의 경보를 하나씩 유도한다. 기본 10만·50만 행을 각각 새 프로세스에서 3회 실행한다. 생성·결과 대조 시간을 제외한 처리 시간과 분석 프로세스의 최대 메모리를 출력한다. 실행별 경보와 근거 ID를 사전 정의한 목록과 대조하고 반복 보고서의 SHA-256을 비교한다. 임시 로그는 실행 후 정리한다.

세 번째 명령은 같은 100만 행을 시각순과 전체 무작위 순서(시드 719)로 각각 3회 분석한다. 규칙별 100건씩 총 300건의 경보와 각 근거 ID 순서가 기대값과 일치해야 한다. 입력 순서가 달라도 전체 보고서의 SHA-256이 같아야 통과한다. 이 비교는 유효하고 ID가 고유한 행을 쓴다. 잘못된 행이 있는 파일은 입력 순서에 따라 오류의 원본 줄 번호가 달라진다.

### 1,000만 행 분산·집중 부하

```powershell
.\.venv\Scripts\python.exe -X utf8 -S -m scripts.benchmark_offline_detection --rows 10000000 --repeats 1 --orders shuffled --profile distributed
.\.venv\Scripts\python.exe -X utf8 -S -m scripts.benchmark_offline_detection --rows 10000000 --repeats 1 --orders shuffled --profile concentrated
```

두 명령 모두 파일 전체를 시드 719로 섞는다. 생성기와 결과 대조기는 분석기와 별도 프로세스다. 생성기의 순열 배열과 대조기의 JSON 로딩은 분석기 최대 메모리에 들어가지 않는다. 임시 폴더에 입력 파일 약 1.37 GB 외에 DB와 정렬용 여유 공간을 확보한다.

| 조건 | 합성 입력 | 기대 경보 수 | 경보의 `event_ids` 개수 |
|---|---|---:|---:|
| `distributed` | 장비 50대, 여러 계정, 10분마다 규칙별 한 번 | 3,000 | 32,000 |
| `concentrated` | 장비·출발지·계정 각 하나, 마지막 30만 건을 1초 간격의 두 시각에 배치 | 3 | 301,000 |

집중형은 첫 970만 행에 평상시 패턴을 넣고 마지막 구간에 포트 거절 10만 건, 인증 실패 99,999건과 성공 1건, 허용 송신 10만 건을 넣는다. 송신량 경보에는 직전 4분의 1,000개 ID가 추가된다. 근거 수에는 초기 보류와 이미 포함된 `current_event_ids`를 중복 집계하지 않는다. 실행 시간은 프로세스 시작부터 JSON 저장과 종료까지이며 Windows의 최대 메모리는 분석기 프로세스의 최대 작업 집합(MiB)이다.

### 1,000만 행 전체가 같은 시각인 경우

각 명령은 동일한 이벤트 집합을 ID 오름차순과 전체 무작위 순서(시드 719)로 한 번씩 분석한다. 모든 행의 시각은 `2026-01-01T00:00:00.000000Z`다. 기본 1,000만 행 대신 빠르게 확인하려면 `--rows 10000`을 붙인다.

```powershell
.\.venv\Scripts\python.exe -X utf8 -S -m scripts.benchmark_same_time --case ports
.\.venv\Scripts\python.exe -X utf8 -S -m scripts.benchmark_same_time --case login
.\.venv\Scripts\python.exe -X utf8 -S -m scripts.benchmark_same_time --case outbound
```

| 조건 | 단일 대상 입력 | 기대 결과 |
|---|---|---|
| `ports` | 한 장비와 한 출발지에서 포트 80·443을 번갈아 거절하고 가장 큰 ID에서 8443 거절 | 경보 1건. 근거는 전체 ID |
| `login` | 한 계정에서 9,999,999회 실패하고 가장 큰 ID에 성공 1회 | 경보 0건. 동시각의 성공을 먼저 처리하므로 실패 직후 성공했다는 시간 근거가 없다 |
| `outbound` | 한 장비에서 행마다 40바이트 송신 | 총 400,000,000바이트. 이전 구간이 없어 1건 보류. 전체 근거와 현재 구간의 ID가 모두 일치해야 한다 |

검증기는 ID 배열을 한 줄씩 읽어 인덱스에서 계산한 기대 ID와 비교한다. 이후 두 보고서의 전체 바이트를 비교한다. 읽기 순서와 파일 크기 확인을 위해 출력 JSON에 입력·보고서 해시, 검사한 ID 수와 실행별 측정값을 남긴다. 생성한 로그와 보고서 원문은 종료 시 임시 폴더와 함께 정리한다.

시간은 별도 CLI 프로세스 시작부터 종료까지이며 입력 생성과 결과 검증은 제외한다. 최대 메모리는 CLI 프로세스 기준이다. 임시 디스크는 SQLite 파일과 보고서 저장용 임시 파일의 **같은 시점 크기 합계**를 측정한 최댓값이다. 표본 사이에 50ms 대기를 요청하며 실제 간격은 운영체제와 부하에 따라 길어질 수 있다. 입력 파일·완성된 보고서는 별도다. 이 수치는 논리적 파일 길이 기준이며 짧은 순간의 최대치나 디스크의 물리적 할당량과 차이가 날 수 있다. 파일 관측 코드는 Windows와 procfs가 있는 Linux용이다.

[1,000만 행 동시각 검증 기록](../reports/offline_detection_same_time_20261224/README.md)
