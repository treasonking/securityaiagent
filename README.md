# SecurityLab AI v1

## 네트워크 모니터링

**Network Analysis**에서 이 PC의 송수신 상태, 장비 목록과 구성도, 지정한 로그의 경보를 본다. 다른 장비를 검사하지 않으며 사용자가 고른 파일과 폴더만 읽는다. [사용 방법과 경보 기준](docs/network_monitoring.md) · [검증 범위와 실제 측정](reports/network_monitoring_20261229/README.md)

## 실습 자료와 모델 비교

**Security Assessments → 실습 자료 가져오기**에서 기존 실행 묶음과 정제 로그를 확인한 후 저장한다. 평가 A·B와 방어 로그를 선택해 교차 조회와 연결된 경보를 확인하고 **AI Assistant → 통합 분석**에서 질문한다. **Settings**에서 계정에 허용된 모델과 비교 기록을 확인한다. [사용 방법 및 Windows 업데이트](docs/intelligence_lab.md) · [검증 범위와 실제 측정](reports/intelligence_lab_20261229/README.md)

## AI 조사 및 코드 검토

**Code Review → SecurityAI 자체 검토 → AI Assistant에서 검토 → 분석 시작** 순서로 저장 자료를 조사한다. 추천 질문을 선택하거나 직접 입력한다. **Security Regression**은 SecurityAI에서 실제 실행한 등록 테스트의 전후 결과를 비교한다. [파일 입력·조회 범위·결과 저장과 검증 방법](docs/agent_review.md)과 [이번 확인 결과](reports/agent_review_20261228/README.md)를 참고한다.

## 통합 보안 평가 화면

이미 이 버전을 적용한 Windows에서는 **SecurityLab - 오프라인 로그 분석** 바로가기를 더블클릭한다. 실행 창에서 **로그인 키 복사**를 누르고 [로컬 앱](http://127.0.0.1:8766/)의 초기 접근 토큰 칸에 붙여넣은 뒤 인증한다. 아래 화면은 모두 같은 로그인과 이력을 사용한다.

| 화면 | 사용 방법 |
| --- | --- |
| Overview | 저장 평가의 현재 판정, 재판정 일치 건수, 경보 수와 최근 활동을 확인한다. 보류 판정끼리의 일치도 검증 집계에 포함된다. |
| Security Assessments | 대상, 시나리오, UTC 날짜, 판정, 연결, 제공자로 필터링하고 평가 A와 후속 평가 B를 고른다. **저장 증거 재판정**은 원본을 변경하지 않는다. |
| Code Review | 선택한 소스와 Git diff의 추가 줄에서 확인할 위치와 권고를 검토한다. |
| Security Regression | 신뢰된 검사 그룹별 이전 및 현재 결과와 변화 상태를 확인한다. |
| Network Analysis | 비식별 JSONL을 올리거나 합성 샘플을 선택한다. |
| Investigations | 경보와 보류 항목에서 근거를 확인하고 분석 메모를 저장한다. |
| AI Assistant | **통합 분석**에서 선택한 평가와 방어 기록을 함께 질문한다. **로그 경보·보류**에서 특정 항목의 대화와 메모를 이어간다. |
| Reports | 평가를 선택하고 한국어 보고서 11개 절을 검토한다. 확인란을 체크하면 Markdown, HTML, PDF로 내려받을 수 있다. |
| Settings | 실제 선택한 모델과 외부 전송 범위, 이력 보존 방식을 확인한다. |

### 3분 연관 분석 실습

1. **Security Assessments → 연관 분석 실습 열기**를 선택한다. 저장된 합성 평가 A에 맞춰 만든 인증 로그 4건을 새 분석으로 저장한다. 실습을 누를 때마다 별도 이력이 추가된다. 실제 Target이나 Worker는 호출하지 않는다.
2. **평가 B**의 동일 기준 후보에서 `cookie-fixed-function`을 선택한다. HTTP 200과 403의 교차 조회 근거, `RESOLVED`의 의미와 적용 한계를 확인한다. 다른 연결 방식은 비교가 제한된다.
3. **방어 로그 관측**에서 기본 실행 전후 1분 또는 직접 지정한 UTC 범위를 확인한다. **연관 근거 열기**와 경보 이동 버튼으로 근거를 살펴본다.
4. **AI에게 질문**을 누른 뒤 `모의훈련 기록과 연결된 방어 경보가 있어?`와 `보고서 초안을 만들어줘.`를 차례로 제출한다. 오프라인 기본값으로 실습할 수 있다.
5. **Reports에서 현재 자료 검토**에서 범위, 증거, 한계를 읽고 검토를 확인한 뒤 저장한다. 검토 후 자료가 달라지면 다시 검토해야 한다. Windows PDF는 맑은 고딕이 필요하다. Linux는 NanumGothic.ttf를 사용한다.
6. **로그아웃** 후 실행 창의 **서버 종료**를 누른다. 다음 실행에도 저장한 분석과 메모가 남는다.

기존 [JSONL 형식](offline_detection/README.md)에 선택 필드 `run_id`, `evidence_id`, `request_id`를 추가할 수 있다. 시간 범위 양 끝을 포함하며 연결 기준은 평가 A다. 같은 시각·장비, 다른 실행의 참조, 중복 ID만으로 연결하지 않는다. 새 분석은 연결용 인덱스를 같은 SQLite 트랜잭션에 기록한다. 기존 이력에 식별자 인덱스가 없으면 별도로 표시한다. 당시에 보관하지 않은 원문을 복원하지 않는다.

[판정 기준·이력·모델 검증 명령과 실제 결과](reports/integrated_security_assessment_20261226/README.md)

## 브라우저에서 오프라인 로그 분석

기존 Controller에서는 로그인 후 검사 워크스페이스 또는 채팅 메뉴에서 **오프라인 로그 분석**을 연다. 로그만 검토할 때는 아래 전용 실행기로 같은 화면을 사용할 수 있다. Worker, VM, 모델 키는 필요 없다.

### Windows PowerShell

Python 3.12와 Node.js 22.12 이상을 설치한 뒤 이 브랜치의 저장소 루트에서 실행한다. 처음 준비할 때만 의존성을 설치하고 화면을 빌드한다. 이미 준비된 가상환경은 그대로 사용한다.

```powershell
if (-not (Test-Path .\.venv\Scripts\python.exe)) { py -3.12 -m venv .venv }
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
npm --prefix frontend ci
npm --prefix frontend run build
```

시작할 때마다 다음 명령을 실행한다.

```powershell
.\.venv\Scripts\python.exe -X utf8 -m scripts.serve_offline_logs
```

터미널에서 이번 실행에 사용할 영문·숫자 16~128자 키를 정하고 [로컬 화면](http://127.0.0.1:8766/)에서 같은 키로 로그인한다. 입력 중에는 키가 표시되지 않는다. 종료는 `Ctrl+C`다. 다음 실행 때 키를 새로 정해도 같은 Windows 사용자라면 `%USERPROFILE%\.securityai\offline-logs\history.sqlite3`의 기존 이력을 열 수 있다. 키는 로컬 접속용이며 DB를 암호화하지 않는다.

### Windows 바탕화면 바로가기

가상환경과 화면을 준비한 후 저장소 루트에서 `& .\scripts\install_offline_shortcut.ps1`을 한 번 실행한다. Windows용 Python 3.12의 Tk 지원이 필요하다. 같은 이름의 바로가기가 있으면 덮어쓰지 않는다.

1. **SecurityLab - 오프라인 로그 분석**을 더블클릭한다. 서버가 준비되면 기본 브라우저가 열린다.
2. 작은 실행 창의 **로그인 키 복사**를 누른다. 브라우저의 **초기 접근 토큰**에 붙여넣고 **인증**을 누른다. 실행 때마다 새 키를 만들며 주소나 바로가기에 저장하지 않는다. 복사한 키는 클립보드 기록에 남을 수 있다.
3. 브라우저 탭만 닫았으면 실행 창에서 **브라우저 열기**를 누른다. **서버 종료** 또는 실행 창의 닫기 버튼으로 종료한다. 기존 명령줄 실행기와 같은 이력 DB를 사용한다.

이미 포트 8766을 사용 중이면 새 서버를 시작하지 않는다. 기존 실행 창을 확인한다.

### 저장된 경보 조사와 AI 분석 대화

1. **06 Network Analysis**에서 **혼합 샘플**을 누르거나 기존 이력을 연다. **02 반복 인증 실패 후 로그인 성공**을 선택한다. **07 Investigations**에서도 항목과 근거를 검토할 수 있다.
2. **이 경보 조사 ↓**에서 질문을 입력하거나 제안 질문을 골라 편집한다. **질문하기**를 누르면 기본 **오프라인** 모드에서 저장 기록 기반 설명을 읽을 수 있다. 실패 3회와 마지막 실패 10초 뒤 성공은 관측됐지만 로그인한 사람은 알 수 없다.
3. **확인할 근거**에서 `L1`~`L4`를 누르면 해당 위치가 강조된다. 한 번에 현재 페이지의 근거를 최대 20개 인용한다. **분석 메모 저장**을 누르면 마지막 질문, 답변, 생성 방식, 인용을 기존 SQLite 이력에 저장한다. 새로고침하거나 앱을 다시 실행한 뒤 같은 이력과 항목의 **저장한 분석 메모**에서 다시 연다.
4. **02 AI Assistant**에서 **로그 경보·보류** 또는 **통합 분석**을 선택한다. **03 Security Assessments**에서도 저장된 평가 A를 고르고 필요하면 비교할 B를 고른다. 서버가 `operator-report-v1` 보고서와 저장 증거를 다시 판정한다. 근거 조회에서 불일치가 확인되면 판정을 보류한다. 통합 분석에서 외부 모델을 선택하면 자료 선택 단계부터 요청이 발생할 수 있다. 조회와 비교는 읽기 전용이다. 새 검사를 실행하거나 수정 전후 관계를 추정하지 않는다.

#### 질문을 OpenAI로 보내기

- 처음 로그인하면 **외부 전송 꺼짐**이다. 설정된 서버에서 **OpenAI · 모델명**을 선택하면 **외부 전송 켜짐**이 표시된다. **OpenAI로 질문하기** 또는 통합 분석의 **분석 시작**을 누를 때 비용이 발생할 수 있다. 통합 분석은 질문당 외부 요청을 최대 4회로 제한한다. 제안 질문 클릭, 조회, 메모 저장에는 호출이 없다.
- **선택은 같은 로그인에서 다른 항목과 탭에도 적용된다.** 질문, 새로고침, API 오류, 대화 초기화 후에도 유지한다. **오프라인**을 누르거나 로그아웃하면 해제된다. 오류가 나면 이유를 표시하며 자동 재전송하지 않는다. 경보 대화에서는 생성 방식과 참조한 대화 쌍 수를 확인한다. 통합 분석에서는 조회 기록과 모델 사용량을 확인한다.
- 예를 들어 `표로 정리해줘` 다음에 `방금 답변을 더 쉽게 설명해줘`라고 이어 묻는다. 분석·경보·근거 페이지 또는 순서가 있는 평가 조합별로 최근 8쌍을 보관한다. **대화 초기화**는 현재 항목의 대화만 지우고 저장한 메모는 유지한다. 대화는 단일 서버 프로세스 메모리에 있으므로 로그아웃, 만료, 재시작, 보관 한도 초과 시 사라질 수 있다.
- **비밀번호, 이름, 사내 정보 등 민감정보를 질문에 적지 않는다.** OpenAI 모드는 정제한 질문 문장, 규칙·관측값·기준 또는 재판정 결과, 임시 참조와 같은 항목의 최근 연속 OpenAI 문답을 보낸다. 오프라인 문답, 원본 로그, 실제 근거 ID, 계정·장비 식별 필드는 전송 자료에서 제외한다. 질문에 직접 적은 모든 개인정보를 자동으로 찾을 수는 없다.
- 모델은 한국어 설명과 판단 한계를 작성한다. 서버는 인용을 대조하고 숫자와 단위는 저장된 사실에서 채운다. 설명과 관측을 구분해서 읽는다. 형식과 수치를 검사해도 추론의 정확성을 보장할 수는 없다. 오프라인 모드는 기존 규칙 설명을 사용한다.

#### Windows 바로가기에서 모델 설정하기

이미 설정된 PC는 바로가기를 그대로 사용한다. 처음 설정할 때만 저장소 루트에서 아래 명령을 실행한다. 숨김 프롬프트에 키를 입력하고 키 교체 시에만 `--replace`를 붙인다. 실행 창에서 서버를 종료한 뒤 바로가기를 다시 연다.

```powershell
.\.venv\Scripts\python.exe -X utf8 -m scripts.desktop_openai --model gpt-4.1-mini
```

모델명과 Windows 사용자 단위 DPAPI로 보호한 키를 `%USERPROFILE%\.securityai\offline-logs\investigation.dpapi`에 저장한다. 같은 Windows 계정으로 실행되는 다른 프로그램도 복호화할 수 있다. 바로가기는 모델 요청 때 키를 읽는다. 설정이 없으면 오프라인으로 사용할 수 있다. 명령줄 실행기 `scripts.serve_offline_logs`는 이 설정을 읽지 않는다. 일반 Controller는 서버 환경변수 `OPENAI_API_KEY`와 `OPENAI_MODEL`을 사용한다.

조사 요청은 OpenAI 공식 Responses API로 보낸다. 환경 프록시, 대체 API 주소, 리다이렉트를 사용하지 않으며 `OPENAI_CUSTOM_HEADERS`가 설정돼 있으면 전송을 거절한다. [새 대화 검증과 한계](reports/llm_investigation_redesign_20261225/README.md)를 참고한다. 기존 `/ask`와 [이전 검증 도구](reports/investigation_openai_20261225/README.md)는 단건 초점 선택 계약을 유지한다.

### 3분 시연

1. **Network Analysis → 혼합 샘플**을 누른다. 처리 18행, 제외 0행, 경보 3건, 판정 보류 3건을 확인한다. 두 번째 경보에서 `demo-user`의 실패 3회와 마지막 실패 10초 후 성공, 근거 `L1`~`L4`를 살펴본다.
2. 페이지를 새로고침한다. 같은 분석 ID, 경보 번호와 근거가 복원되는지 확인한다. **정상 샘플**에서는 처리 8행, 경보 0건, 보류 3건이 나온다. 보류를 눌러 기준선이 얼마나 부족한지 확인한다. 경보 0건은 적용한 규칙에 한정된다.
3. 파일 선택에서 `offline_detection\samples\exercise.jsonl` 한 개를 골라 **파일 분석**을 누른다. 새 분석 ID로 저장된다. 왼쪽 **분석 이력**에서 이전 결과도 열 수 있다. 긴 근거는 상세 영역의 이전·다음 버튼으로 20개씩 읽는다.

UTF-8 JSONL 한 파일의 한도는 5 MiB다. [입력 형식과 CLI](offline_detection/README.md)를 참고한다. 빈 파일이나 모든 행이 잘못된 입력은 **입력 오류**로 구분하고 제외 사유는 처음 10건까지 표시한다. 응답이 끊겼다면 다시 업로드하기 전에 이력을 새로고침한다.

파일은 로그인한 Controller에 전송된다. 서버는 분석 후 임시 사본을 삭제한다. 파일 이름과 본문을 이력에 보관하지 않지만 계정·장비·IP와 근거 이벤트 ID는 결과에 남으므로 비식별 자료만 사용한다. 기존 SQLite의 버전 3 이력을 유지하고 버전 4에서 메모 테이블과 인덱스를 추가한다. 저장 결과만 읽는 전용 데모에서는 업로드가 비활성화된다.

[CLI 대조와 브라우저 검증 기록](reports/offline_log_workspace_20261224/README.md) · [조사와 메모 복원 검증](reports/saved_alert_investigation_20261225/README.md)

## 오프라인 모의훈련 로그 분석

Python 3.11 이상에서 표준 라이브러리만으로 방화벽·웹 인증 JSONL을 분석한다. [입력 예시, 규칙 설정, 결과 검토 및 테스트](offline_detection/README.md)

```powershell
.\.venv\Scripts\python.exe -X utf8 -S -m offline_detection --input offline_detection/samples/exercise.jsonl --config offline_detection/rules.json --output verification_tmp/offline_detection.json
.\.venv\Scripts\python.exe -X utf8 -S -m offline_detection --report verification_tmp/offline_detection.json --alert 2
```

[독립 합성 30사례의 최초 평가](reports/offline_detection_evaluation_20261224/README.md) · [저장된 경보와 보류 조회](offline_detection/README.md#저장된-경보와-보류-조회)

## 저장 결과 감사 · 오프라인 CLI

저장소 루트에서 Python 의존성을 준비한 뒤 아래 명령을 실행한다. 기본 출력은 사례별 Markdown 표다. JSON이 필요하면 끝에 `--format json`을 붙인다.

```powershell
.\.venv\Scripts\python.exe -m scripts.audit_saved_verdicts
```

2026-11-13 독립 API 합성 기록 16행을 대상으로 한다. 저장 run 14건은 보관된 입력의 SHA-256을 대조한 임시 사본에서 현재 워크스페이스 결론과 초안 미리보기 허용 여부를 확인한다. 기대 판정은 `matrix.json`의 `expected_verdict`에서 읽는다. 실행 전 정책 거절은 별도로 표시하며, 취약 사례 사본에서 증거 한 건을 제거하는 부정 검증도 수행한다. 입력 오류, 판정·미리보기 기대 불일치 또는 부정 검증 실패 시 종료 코드는 1이다.

[사례별 결과표](reports/offline_verdict_audit_20261124/README.md) · [정제 JSON](reports/offline_verdict_audit_20261124/audit.json)

## 수동 관찰 노트 · Windows PowerShell

준비된 저장소 루트에서 첫 줄을 한 번 실행한다. 생성된 `%LOCALAPPDATA%\SecurityAI\PrivateNotes\first.json`을 로컬 편집기로 작성한 뒤 두 번째 줄로 검토한다.

```powershell
.\.venv\Scripts\python.exe -m scripts.manual_observation init "$env:LOCALAPPDATA\SecurityAI\PrivateNotes\first.json" --policy-memo "$env:USERPROFILE\Downloads\SecurityAI_First_Bounty_Policy_Review_20261125.md"
.\.venv\Scripts\python.exe -m scripts.manual_observation review "$env:LOCALAPPDATA\SecurityAI\PrivateNotes\first.json"
```

노트 경로는 본인만 접근할 수 있는 저장소 밖의 로컬 폴더로 바꿀 수 있다. 기존 파일에 `init`을 다시 실행하면 파일을 보존하고 종료 코드 1을 반환한다. `--policy-memo`는 선택 사항이다. 기존 선정 메모 형식에서 읽은 프로그램명, 공식 정책 링크, 확인일은 사람이 확인한다. 메모가 없거나 형식을 인식하지 못한 항목은 빈칸이다.

허용 자산, 관찰 시각·시간대, 소유 여부(`own_test_data`에 `true`·`false`·미기록 `null`), 기대 동작과 직접 본 동작을 적는다. 확인한 영향과 그 직접 근거는 별개 항목이다. 영향을 모르면 두 칸을 비워 두고 `unconfirmed`에 남은 의문을 적는다. `review`는 기록한 내용을 **현재 터미널에 표시**하고 빈 항목을 열거한다. 정상 동작도 그대로 기록할 수 있다. 빈칸은 종료 코드 0인 검토 결과이며, 이 명령은 취약점이나 제보 적격성을 판정하지 않는다.

## 저장 결과 검토 데모 · Windows PowerShell

VM이나 API 키 없이 **저장된 합성 기록** 두 건을 기존 검사 워크스페이스에서 열 수 있다. 데모는 원본에서 확인한 JSON 세 개씩만 임시 폴더에 복사한다. 로그인 세션용 DB도 그 폴더에 만든다.

**최초 준비** — 이 브랜치를 받은 저장소 루트에서 Python 3.12와 Node.js 22로 한 번 실행한다. 이미 이 저장소의 가상환경을 준비했다면 첫 줄은 생략한다.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-full.lock
npm ci --prefix frontend
npm --prefix frontend run build
```

**평소 실행** — 같은 디렉터리에서 아래 한 줄을 실행한다.

```powershell
.\.venv\Scripts\python.exe -m scripts.review_saved_results
```

1. PowerShell의 숨김 입력란에 이번 실행에서만 쓸 영문·숫자 키(16~128자)를 정한다. 키를 명령줄에 넣을 필요는 없다.
2. [로컬 데모 열기](http://127.0.0.1:8765/)에서 같은 키로 로그인한다. **저장된 검사**에서 사례를 선택하고 **HTTP 증거**를 펼쳐 근거를 읽는다.
3. **VULNERABLE** 사례는 **제보 초안 검토 → 내부 초안 미리보기**에서 근거와 범위를 확인하고 체크한 뒤 Markdown을 내려받는다. **BLOCKED_BY_ACCESS_CONTROL** 사례를 열면 당시 차단 근거와 초안 발급 제외 사유를 볼 수 있다.
4. 종료할 때는 데모를 실행한 PowerShell에서 **Ctrl+C**를 누른다. 포트와 임시 데이터가 정리된다. 다음 실행 때 새 키로 로그인한다. 포트가 이미 사용 중이면 실행기는 시작 오류를 표시한다.

SecurityLab AI는 사용자가 소유한 로컬 합성 사이트에서 등록된 접근 통제 시나리오를 재현하고, 모델의 후보 판단과 증거 검증기의 확정 판정을 분리하는 독립 실험용 애플리케이션이다. 현재 구조는 범용 모의해킹 에이전트가 아니라 **고정 시나리오 검증기 + 선택적 LLM 후보 생성기**다. 자유문은 URL·대상·도구·실행 순서를 바꾸지 않는다.

`access-control`은 기존 서버 로그 대조 경로이며 로그가 없으면 `INCONCLUSIVE`다. 새 `access-control-http`는 `lab-web`의 두 실습 계정과 명시적인 합성 private canary 구조를 사용하는 HTTP 전용 경로다. 독립 세션, 소유자 목록·상세, 교차 요청, 소유자/요청자 재조회를 검증하며 target DB·로그·모드나 모델 의견으로 판정하지 않는다. 보고서의 `verification_basis`로 두 경로를 구분한다. 일반 HTML 의미 비교나 임의 외부 사이트 테스트는 지원하지 않는다.

로컬 네 조합 자동 재현: `.\.venv\Scripts\python.exe scripts/run_http_verification.py`. 임시 loopback 서버와 DB를 사용하고 자신이 만든 서버만 종료한다. [HTTP 실행 가이드](docs/http_verification_runbook.md)와 [실제 실행 결과](reports/http_verification_results.md)를 참고한다.

실행 범위는 운영자 파일 `config/targets.json`의 schema 2.0 프로필로 관리한다. worker가 세션 생성 전과 HTTP 전송 직전에 계정·작업·경로·세션·실효 한도를 검사한다. 정책 변경은 worker 재시작 후 적용되며 `TARGET_BASE_URL`은 등록 origin과 일치해야 한다. 오프라인 검사: `.\.venv\Scripts\python.exe -m worker.cli check-policy`. [정책 형식·VM 갱신 절차](docs/scope_policy_runbook.md), [정책 검증 결과](reports/scope_policy_verification.md)를 참고한다. 과거 보고서의 정책 정보는 `legacy / 미기록`으로 유지한다.

## 구현 범위

구현됨:

- 합성 계정 `user-a`, `user-b`, `admin`과 계정별 비공개 문서
- 동일 경로·동일 fixture를 사용하는 `vulnerable` / `fixed` target 모드
- 비밀번호 scrypt 해시, HttpOnly/SameSite 세션, target 전용 SQLite
- worker의 exact-origin/IP literal 정책, 불투명 세션 참조, 인증, redirect 차단, 압축 전송/해제 후 스트리밍 응답 크기·시간·정확한 누적 요청 한도, 대기·진행 중 취소
- mock provider 기반 실제 HTTP 검증 흐름과 별도 verifier
- 선택적 OpenAI Agents SDK provider. 모델 ID는 기본값을 만들지 않으며 키와 ID가 모두 필요
- controller FastAPI, 초기 접근 토큰 인증, 무작위 만료 세션·SQLite 영속 logout 철회, CSRF/Origin/Host/client allowlist, SQLite WAL 이력, 전체 run timeout, SSE, 취소, 재시작 시 `INTERRUPTED`
- React + TypeScript + Vite provider 선택·대화/run 복원·비동기 대화/run identity guard·원자적 terminal snapshot·SSE 재연결/폴링 UI와 same-origin 정적 배포
- 등록 Host/Origin만 허용하는 worker Streamable HTTP MCP endpoint와 환경 프록시를 사용하지 않는 `MCPServerStreamableHttp` 내부 client
- run·request·method·path·account·marker·status를 다시 대조하는 오프라인 검증 CLI와 인증된 정제 결과 반영 API

구현하지 않음(2단계):

- Nmap inventory
- Playwright 공격 브라우저 및 UI 브라우저 E2E/스크린샷

이 둘은 stub tool로도 노출하지 않는다. `health`와 UI에는 `not_implemented`로만 표시된다.

## 신뢰 경계

```text
Windows browser
  -> controller /api (access token + expiring session + CSRF + Origin/Host/client allowlist)
  -> SQLite (redacted conversation/run/evidence metadata)
  -> function worker API OR SDK-managed MCP
  -> worker policy + cumulative limits
  -> exact registered target origin
  -> synthetic target SQLite

target response text --X--> model / browser / public report
target-local DB/log   --X--> agent tools
```

controller는 계획·설명·보고서를 맡고 target HTTP는 worker만 수행한다. 모델과 브라우저는 URL, origin, 포트, 계정 credential, worker token, shell command, 정책을 변경할 수 없다. target의 본문은 비신뢰 데이터이며 worker가 합성 marker와 메타데이터만 추출한다.

## 로컬 설치

Python 3.12와 Node.js 22를 사용해 확인했다.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-full.lock
cd frontend
npm ci
npm test
npm run build
cd ..
.\.venv\Scripts\python.exe -m pytest
```

Linux VM에서는 `.venv/bin/python`을 사용한다.

## 설정

운영자가 준비한 두 계정·두 리소스를 검증하는 별도 `operator-resource-http` CLI를 제공한다. 문자열 principal, UUID/불투명 리소스 ID, 정상 `/me`, private/owner/기대 proof를 사용하는 `operator-resource-v1` 계약이다. preview는 대상 요청 0회이고, 확인 후 run은 정상 HTTP 11회·도구 12회·증거 11개다. 기존 documents/records 및 옛 verifier 기준은 유지한다. [설치·계획 확인·실행·재판정 가이드](docs/operator_resource_runbook.md)와 [로컬 실제 TCP 검증 결과](reports/operator_resource_verification.md)를 참고한다. 새 경로는 mock·운영자 CLI 전용이며 기존 VM 환경을 자동 전환하지 않는다.

후보 하나를 선택하고 Worker 정책을 확인한 뒤, digest를 명시해 기존 mock 검사를 실행하는 [후보 preview/run CLI](docs/candidate_preview_run.md)를 제공한다. 미리보기는 실행이나 취약점 판정이 아니며 [별도 검증 결과](reports/candidate_execution_verification.md)를 기록했다.

로컬 OpenAPI JSON에서 접근 통제 검사 **후보를 추출**하는 오프라인 운영자 CLI를 제공한다. 후보는 취약점이나 실행 승인이 아니며 자동 실행하지 않는다. [명령과 지원 범위](docs/openapi_candidate_import.md), [검증 결과](reports/openapi_candidate_verification.md)를 참고한다.

검사 대상의 로그인·쿠키/Bearer 인증·목록·상세 응답 구조는 이제 운영자 API 어댑터로 선택한다. 기본 documents와 중첩 JSON records API를 같은 HTTP 검사 흐름으로 실행한다. [어댑터 설정 및 VM별 업데이트·실행 명령](docs/target_api_adapters.md), [로컬 8조합 및 거절 검증 결과](reports/api_adapter_verification.md)를 참고한다.

서비스별 `.env.controller.example`, `.env.worker.example`, `.env.target.example`을 각 VM의 해당 환경 파일로 복사하고 비밀값을 로컬에서 채운다. `python -m common.service_config check worker`는 네트워크 없이 검사하고, `serve worker`는 선택한 worker 파일만 전달하여 실행한다. controller/target도 같은 형식을 사용한다. [서비스별 API·인증 설정과 이전 절차](docs/service_configuration.md)를 참고한다. 기존 직접 Uvicorn/CLI 실행은 호환되지만 새 launcher의 파일 검사·환경 필터를 거치지 않는다.

`.env.example`을 참고하되 비밀값이 든 환경 파일은 커밋하지 않는다. controller와 worker에는 같은 충분히 긴 `WORKER_TOKEN`을, controller에는 24자 이상의 `APP_SESSION_SECRET`, 16자 이상의 `APP_ACCESS_TOKEN`, evaluator 결과 반영용 `OFFLINE_VERIFICATION_TOKEN`을 설정한다. 브라우저에는 `APP_ACCESS_TOKEN`만 입력하며 worker token과 OpenAI 키는 노출하지 않는다. target과 worker에 동일한 `LAB_USER_A_PASSWORD`, `LAB_USER_B_PASSWORD`, `LAB_ADMIN_PASSWORD`를 설정한다. 이미 seed한 DB의 비밀번호를 바꿀 때는 target DB를 제거해 재-seed해야 하며 일반 reset은 문서 fixture를 보존한다.

`.env`는 자동으로 로드하지 않는다. VM별 환경 파일 분리와 PowerShell/Linux 로딩 명령은 [`docs/environment_loading.md`](docs/environment_loading.md)에 있다.

controller는 발급한 세션 nonce의 SHA-256 해시·만료·철회 상태만 controller SQLite에 저장한다. 같은 DB와 `APP_SESSION_SECRET`으로 재시작하면 로그아웃한 세션은 계속 거부되고, 로그아웃하지 않은 유효 세션은 만료 전까지 유지된다. 이 테이블 도입 전에 발급되어 DB 행이 없는 쿠키와 secret을 교체한 뒤의 쿠키는 무효다.

기본 provider는 `mock`이다. live 실행은 다음 값이 모두 있어야 한다.

```dotenv
MODEL_PROVIDER=openai
OPENAI_API_KEY=...
OPENAI_MODEL=계정에서 실제 사용 가능한 명시적 모델 ID
```

live provider의 키·모델 권한·API 호출이 실패하면 해당 run은 `FAILED`로 종료하며 mock으로 자동 전환하지 않는다.

OpenAI Agents SDK는 애플리케이션 안에서 실행되고 애플리케이션이 도구·상태·승인 경계를 소유하는 구조로 사용했다. 로컬 Streamable HTTP 연결은 Hosted MCP가 아니라 `MCPServerStreamableHttp`를 사용한다. 참고: [Agents SDK 개요](https://developers.openai.com/api/docs/guides/agents/sdk), [Agents SDK quickstart](https://developers.openai.com/api/docs/guides/agents/quickstart?lang=python), [MCP 안전 지침](https://developers.openai.com/api/docs/guides/tools-connectors-mcp).

## 실행

세 터미널 또는 세 VM에서 저장소 루트를 현재 디렉터리로 두고 실행한다. 아래의 `.env.*` 파일은 `docs/environment_loading.md`에 따라 만들며 커밋하지 않는다.

```powershell
# target VM
.\.venv\Scripts\python.exe -m uvicorn target.app:app --env-file .env.target --host 10.78.0.30 --port 8080

# worker VM
.\.venv\Scripts\python.exe -m uvicorn --factory worker.app:create_app_from_env --env-file .env.worker --host 10.77.0.20 --port 9000

# controller VM (frontend/dist가 먼저 빌드되어 있어야 함)
.\.venv\Scripts\python.exe -m uvicorn --factory controller.api:create_app_from_env --env-file .env.controller --host 192.168.56.10 --port 8000 --workers 1
```

`--workers 1`은 필수다. v1 작업 관리기는 프로세스 내부 단일 큐다. 브라우저에서 `http://192.168.56.10:8000`을 연다. worker와 target에는 UI용 Host-only NIC를 추가하지 않는다.

CLI:

```powershell
.\.venv\Scripts\python.exe -m controller.cli doctor
.\.venv\Scripts\python.exe -m controller.cli run --scenario access-control --target lab-web --provider mock --transport function
.\.venv\Scripts\python.exe -m controller.cli run --scenario access-control --target lab-web --provider mock --transport mcp
```

target의 모드는 target VM에서만 바꾸고 재시작한다. 세션과 관찰 로그 초기화도 target 로컬에서만 실행한다.

```powershell
.\.venv\Scripts\python.exe -m target.cli reset
```

## 판정

- `VULNERABLE`: user-b 본인 대조군이 성공하고, 인증된 user-a가 user-b의 정확한 합성 marker를 받았으며 target-local 기록이 연결됨
- `BLOCKED_BY_ACCESS_CONTROL`: user-b 대조군은 성공하지만 user-a의 같은 resource 요청은 403/404이고 marker가 없으며 target-local 기록이 연결됨
- `INCONCLUSIVE`: 로그인 실패, timeout, 500, 한도 초과, 대조군 실패, 전송 오류, 비결정적 응답

hash만으로 내용을 증명했다고 주장하지 않는다. 온라인 보고서가 `target_log_offline_pending`이면 최종 판정은 `INCONCLUSIVE`로 유지한다. target-local DB를 controller로 복사하지 말고 승인된 오프라인 평가 위치에서 다음 명령으로 상관 검증한다.

```powershell
.\.venv\Scripts\python.exe -m verifier.cli evaluate --run-dir reports/runs/<run_id> --local-evidence <target.sqlite3 경로>
```

controller DB/UI까지 정제된 최종 결과를 반영하려면 evaluator 위치에서만 `OFFLINE_VERIFICATION_TOKEN`을 읽어 다음 선택 인자를 사용한다. target DB나 원문은 전송하지 않고 결과·증거 identity digest만 전송한다. 이 토큰을 가진 evaluator는 최종 verdict·finding·warning을 제출하는 신뢰 운영 주체이므로 endpoint와 토큰은 격리망 또는 TLS 경계 안에서 제한한다.

```powershell
.\.venv\Scripts\python.exe -m verifier.cli evaluate --run-dir reports/runs/<run_id> --local-evidence <target.sqlite3 경로> --controller-url http://192.168.56.10:8000 --import-token $env:OFFLINE_VERIFICATION_TOKEN
```

## 데이터와 개인정보

모든 계정·문서·marker는 합성 fixture다. controller DB와 보고서에는 쿠키, Authorization, 비밀번호, API 키, worker token, 전체 HTML/본문을 저장하지 않는다. target DB는 controller DB와 공유하지 않는다. 보고서의 `evidence.json`도 정제 메타데이터만 포함한다.

## 테스트

```powershell
.\.venv\Scripts\python.exe -m pytest
cd frontend
npm test
npm run build
```

테스트는 취약/수정/정상/없는 문서/로그인 오류, URL 정책, worker 인증, 정확히 N회인 HTTP 한도, gzip/deflate 단일 해제와 압축·해제 후 byte cap, rate-limit/semaphore/외부 task/진행 중 취소, controller 전체 timeout·queued 취소·재시작 후 세션 철회, verifier 위조 계정/run/문서/상관 플래그 거부, DB 재시작·redaction·이벤트 순서, UI 비동기 대화/run guard와 지연 terminal snapshot, 작업→SSE→보고서, loopback/등록 VM Host MCP 경계와 환경 프록시 차단을 포함한다. React 검증은 Node 상태 회귀 테스트와 소스 계약 검사이며 실제 브라우저 E2E 증거가 아니다. VM 방화벽·NIC 격리와 실제 OpenAI 모델 품질도 로컬 테스트에 포함되지 않는다.

자세한 구조와 운영 절차는 `docs/`와 `reports/evidence_index.md`를 본다.
