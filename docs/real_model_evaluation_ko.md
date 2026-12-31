# 실모델 평가 준비와 비교

이 기능은 RC1 이후 브랜치에 있다. 설치한 RC1은 이전 형식의 세트 파일을 읽는다. 새 화면은 이 브랜치에서 빌드한 앱의 **Settings → 한국어 답변 비교**다. [RC1 사용법](securityai_rc1_user_guide_ko.md)과 [이전 기준선](../reports/rc1_model_benchmark.md)을 함께 참고한다.

## 평가 전 확인

평가는 브라우저에서 시작할 수 없다. CLI는 이번 평가의 [기존 V2 문항](../validation/v2_questions.py), [RC1 문항](../validation/rc1_questions.py)과 임시 SQLite만 사용한다. 사용자 로그나 장비, 실제 사건을 선택하는 옵션은 없다. 기준 시계는 로컬 2026-12-18 정오이며 두 모델의 사건·경보·근거 ID를 고정했다. 평가 작업은 순차적이며 대화는 같은 묶음 안에서만 이어진다.

| 인수 | 문항 수 / 모델 | 선택 기준 |
|---|---:|---|
| quick | 20 | 일반 1·7·13, 기간 1·2·17, 통계 1·6·13, 사건 1~3, 대화 8~10, 설명 2·3, 자료 부족 1, RC1 전제 1·3 |
| standard | 50 | 독립 RC1 세트 전체 |
| full | 150 | V2 전체와 RC1 전체. 인수 생략 시 기본값 |

Quick의 대화 8~10은 수집 상태, 쉬운 후속 설명, 한 문장 요약 순서다. Standard는 Quick을 포함하는 누적 표본이 아니다. 세 규모의 문항은 겹치므로 고유 문항은 150개다. 질문과 채점 기준은 새로 생성하지 않는다.

저장소 루트와 개발용 Python 3.12 가상환경에서 다음처럼 실행한다. 기존 작업 폴더 안에 만든 별도 worktree라면 첫 줄의 경로를 사용한다. 일반 checkout에서는 해당 루트로 이동하고 `$py`를 `.\.venv\Scripts\python.exe`로 바꾼다.

```powershell
Set-Location "$HOME\Downloads\securityaiagent\verification_tmp\real-model"
$py = (Resolve-Path '..\..\.venv\Scripts\python.exe').Path
$label = Get-Date -Format 'yyyyMMdd-HHmmss'
& $py -m validation.rc1_benchmark --size quick --mode offline --output "verification_tmp/offline-$label"
& $py -m validation.rc1_benchmark --size quick --mode double --model gpt-4.1-mini --compare gpt-5.4-mini --output "verification_tmp/double-$label"
```

모델명을 두 개 주어도 double은 SDK의 전송을 로컬 대역으로 바꾼다. 실제 생성은 일어나지 않는다. 모델명이 같아도 대역과 실모델은 구분해서 해석한다.

## 비용 미리보기와 선택적 실모델 실행

[GPT-4.1 mini](https://developers.openai.com/api/docs/models/gpt-4.1-mini)와 [GPT-5.4 mini](https://developers.openai.com/api/docs/models/gpt-5.4-mini)의 2026-12-31 확인 기준, 일반 입력 / 출력 100만 토큰당 USD는 각각 0.40 / 1.60, 0.75 / 4.50이다. 캐시·계약 할인과 세금은 포함하지 않는다. 실행 전 [서버 단가표](../controller/network/usage.py)의 날짜와 공식 가격을 대조한다.

```powershell
Set-Location "$HOME\Downloads\securityaiagent\verification_tmp\real-model"
$py = (Resolve-Path '..\..\.venv\Scripts\python.exe').Path
$plan = @('--mode','live','--size','quick','--model','gpt-4.1-mini','--compare','gpt-5.4-mini','--max-calls','80','--max-tokens','1000000','--max-usd','1.00')
& $py -m validation.rc1_benchmark @plan --preview
```

미리보기에는 키나 인터넷 연결이 필요 없다. 1문항당 입력 2,000, 출력 300토큰의 응답 1회라는 **가정**으로 두 모델 합계 약 $0.0826이다. 모델별 $0.0256, $0.0570이다. 보류는 호출이 없을 수 있고, 의미 계획과 답변을 모두 생성하면 문항당 최대 2회다. 예시 한도는 두 모델 전체 80회, 예약 토큰 100만, 예약 추정액 $1.00이다. 이 값은 유료 이용 승인을 의미하지 않는다.

**별도로 비용을 승인한 뒤에만** 같은 PowerShell 세션에서 다음 명령을 실행한다. 모델을 하나만 평가할 때는 위 배열에서 `--compare`와 그 값을 빼고 한도를 재설정한다.

```powershell
if ((Read-Host '두 모델 합산 최대 추정 USD 1.00을 승인하면 RUN 입력') -ceq 'RUN') {
  $out = "verification_tmp/live-$(Get-Date -Format yyyyMMdd-HHmmss)"
  & $py -m validation.rc1_benchmark @plan --allow-paid --output $out
}
```

실행 시 Windows 암호화 프로필과 서버 허용 목록, OpenAI 계정 목록의 교집합을 사용한다. 카탈로그에 표시되어도 생성 성공은 보장되지 않는다. 기존 출력 폴더는 거절한다. 각 요청 직전에 직렬화한 본문 바이트 수 + 2,048을 입력 예약량으로 잡고 출력 상한 240 또는 720을 더한다. 요청 수·예약 토큰·예약 비용을 하나라도 넘을 때 전송 전에 중단한다. 보수적으로 다음 문항을 위한 2회 여유를 요구한다. 실패한 요청의 예약량은 반환하지 않는다. 로컬 상한은 제공자의 실제 청구 한도를 보증하지 않는다.

요청 거절·타임아웃·검증 실패로 작업이 실패하거나 Ctrl+C가 들어오면 다음 모델로 넘어가지 않는다. 재시도는 자동으로 하지 않는다. 정상 종료 0, 채점 불일치·중단 1, 인수 오류 2, 처리 중 Ctrl+C 130이다. 강제 프로세스 종료나 전원 손실 시 마지막 결과 저장을 보장하지 않는다. 재실행 전에 이미 나간 요청과 비용을 확인한다.

## 결과를 읽는 방법

1. 새 화면에서 같은 실행의 `*-review.json` 두 개를 동시에 연다. 파일당 최대 2 MB, 한 번에 최대 3개다. 다른 규모, 질문·기대값·합성 시계가 다른 새 형식의 파일은 섞지 않는다. 이전 형식은 질문 ID와 문장을 대조하며 자료 동일성을 보증하지 않는다.
2. 두 개 이상이면 무작위 순서로 블라인드 평가가 시작된다. 답변별 **근거와 관측값**을 열고 실제 사건·이벤트 참조와 시간 범위, 수치, 보류 이유를 확인한다. 대화 문항은 앞선 문항부터 검토한다.
3. 설명 품질 1~5, 무근거 주장 유무, 선호 답변 또는 동점·판단 보류와 메모를 기록한다. 블라인드를 해제해 모델과 비용, 처리 수, 실패·오해 문항을 비교한다. 다른 화면으로 이동하기 전에 **검토 메모 내려받기**로 내보낸다. 메모에는 개인정보를 입력하지 않는다.
4. **모델 및 전송**에서 계정 목록을 직접 확인하고 오프라인 상태에서 원하는 기본 모델을 저장한다. 브라우저에는 모델 이름만 저장한다. 다음 로그인도 오프라인이며, 목록을 다시 확인하면 사용할 수 있는 이름만 적용한다. OpenAI 전환은 별도 선택이다. 선택 변경은 진행 중인 대화에 영향을 줄 수 있다.

`*-review.json`의 `complete`는 선택 규모의 완료, `full_pass`는 150건 전부 실행·통과했을 때만 참이다. `author`는 실제 생성, 대역, 오프라인, 서버 보류를 구분한다. `question`은 고정 합성 문항이고 `model_question`은 검증한 모델 응답에 연결된 정제 질문이다. 실패한 미검증 응답은 원문 대신 원인 코드로 남긴다. `*-v2.json`과 `*-rc1.json`은 해당 세트에서 실행한 부분만 담은 호환 파일이다. [채점 기준과 한계](../reports/model_evaluation_readiness.md)를 확인한다.
