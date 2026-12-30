# AI Intelligence Engine V2 검증 기록

2026-12-30 KST · Windows · Python 3.12.16 · Node 22.18.0 · npm 10.9.3

[구조와 제한](../docs/ai_intelligence_v2.md) · [실행 안내](../docs/ai_user_guide_ko.md) · [100문항 결과](model_quality_benchmark.md)

## 검증 기준

- 선행 [PR #25](https://github.com/treasonking/securityaiagent/pull/25)는 `codex/incident-intelligence`의 `c3c1c24f53cc41ae412e4858221c83f92068ba1e`다. 시작과 인계 시 원격 head가 일치했다. 원격 main은 `f87194ecd5f50a76bfc3bca9f8780802f715c466`였다.
- 새 브랜치는 `codex/ai-intelligence-v2`다. 사용 중인 작업 폴더와 별개인 worktree를 만들었다. 사용자의 설치본, DB, 프로필과 바탕화면 바로가기를 교체하지 않았다. Windows 임시 앱은 합성 관측을 사용했다.
- PR #25의 기간 선택은 “오늘 인증 실패 기록 24건을 시간순으로 정리해줘.”에서 최근 24시간, “12월 17일 경보를 시간순으로 정리해줘.”에서 최근 7일이었다. 수정 후 오늘과 12월 17일 하루를 각각 적용했다.

## 실행 결과

| 범위 | 확인한 결과 |
| --- | --- |
| Python 전체 회귀 · `67c3aa6` | 1,266개 통과, 실패 0개, 하위 검사 8개 통과, 경고 40건. 444.84초, 종료 코드 0 |
| 최종 설명 수정 · `abe7eed` | 동일한 파일로 사건·기간·조사·평가 관련 57개 통과. 27.35초 |
| 프런트엔드 · `1a76357` 이후 동일 | Node 테스트 56개 통과. TypeScript와 Vite production build 성공 |
| 합성 100문항 · 최종 설명 | 오프라인 100/100, SDK 대역 100/100. 각 85건 완료, 10건 자료 부족, 5건 확인 요청 |
| 평가 파일 전달 | 두 JSON의 100개 ID와 질문이 모두 대응. 정리 전후 JSON 값 동일. 원본 로그와 비밀 표식, 경로 패턴 미검출 |
| 계정 모델 목록 | 기존 서버 설정과 OpenAI 목록의 교집합에 `gpt-4.1-mini`와 `gpt-5.4-mini`가 있었다. 설정 기본값 `gpt-4.1-mini` 유지 |
| 모델 생성 | 유료 API 호출 0회. `--mode live`만 지정한 경우 출력 파일을 만들지 않고 종료 코드 2로 거절 |

프런트엔드 소스는 `1a76357`에서 고정했다. 전체 Python 실행을 마무리하는 동안 그 입력 커밋의 별도 사본에서 설명을 다듬었다. 이 마지막 차이는 `controller/network/intelligence.py`와 해당 회귀, 오프라인 보고서 채점에 한정했다. 마지막 세 파일을 SHA-256으로 대조해 시험한 사본과 동일함을 확인했다. 전체 테스트 개수에 별도 57개를 더하지 않는다. GUI의 실제 동작과 임시 설치 확인은 오프라인 문구를 마지막으로 다듬기 전의 결과다.

### 재현 명령

작업 트리 루트에서 실행한다. 아래 경로는 이 PC에서 사용한 상위 가상환경과 별도 오프라인 wheel 폴더를 가리킨다. 유료 요청 없이 검사하기 위해 검사 프로세스의 OpenAI 환경변수는 비웠다.

```powershell
$python = '..\..\.venv\Scripts\python.exe'
$base = Join-Path $env:TEMP ('sai-v2-' + [guid]::NewGuid().ToString('N').Substring(0,8))
& $python -X utf8 -m pytest -q -o addopts='' --basetemp=$base -p no:cacheprovider --durations=8
& $python -X utf8 -m pytest -q -p no:cacheprovider tests/test_intelligence_v2.py tests/test_incident_intelligence.py tests/test_benchmark_v2.py tests/test_periods_v2.py
npm --prefix frontend test
npm --prefix frontend run build
$env:npm_config_offline = 'true'
& $python -X utf8 -m validation.windows_update --commit c3c1c24f53cc41ae412e4858221c83f92068ba1e --wheels ..\lab-ai\verification_tmp\wheelhouse --guard-port 8889
& $python -X utf8 -m validation.windows_update --commit 1a763570ddc239dd01864111d74db8d719ce157a --wheels ..\lab-ai\verification_tmp\wheelhouse --guard-port 8889
```

[평가 문서](model_quality_benchmark.md)에 오프라인·SDK 대역별 CLI와 평가 기준을 기록했다. 생성한 DB, 접근 값과 원시 실행 로그는 포함하지 않았다.

## Windows 브라우저에서 직접 확인한 범위

사용 중인 Chrome 창의 접근성 상태를 읽지 못해 Windows의 Codex 내장 브라우저로 검증했다. 각 앱은 별도 loopback 포트, 임시 인증과 임시 DB를 사용했다. 검증 후 서버를 종료했다.

1. **PR #25 최종 UI**에서 실제 자료가 비어 있는 상태로 시작했다. 합성 자료를 선택하면 로그 4건과 인증 실패 3건이 표시됐다. 인증 실패 상세의 세 이벤트, **이 기간을 AI로 분석 →** 이동과 **근거 열기** 복귀 후 합성 자료 선택을 확인했다.
2. **V2**에서 오늘을 선택하고 ‘24건’ 질문을 보냈다. 현지 자정부터 집계한 인증 실패는 3건이었다. 답변과 상세 근거의 시각과 기록 1, 2, 3이 시간순으로 일치했다. 쉬운 재설명에서도 종료 시각까지 같았고 시도자 신원은 단정하지 않았다.
3. 오늘 화면에서 ‘12월 17일’을 묻자 두 기간과 각각의 비교 시각을 제시했다. 질문 기간을 적용하자 17일 자정부터 18일 자정 직전까지만 조회했고 자료가 없어 보류됐다.
4. **SDK 대역**에서 같은 모델로 일반 질문과 표 요청을 보냈다. 두 응답 후 선택이 유지되고 표가 렌더링됐다. 720px 높이에서 질문란은 약 586~630px에 있었다. 세션 사용량과 오프라인 복귀도 확인했다. 대역이 반환한 토큰과 화면상 단가는 실제 사용량에서 제외했다.
5. 대역에서 한도 오류를 주입하고 선택을 유지한 채 명시적으로 재시도했다. 각각 한 번씩 요청했고 `OPENAI_LIMIT` 및 비용 미산출을 확인했다. 지연 응답을 중단하면 **중지됨**으로 전환됐다.
6. 처음에는 비교 파일 열기 도중 브라우저 연결이 만료됐다. 새 임시 앱에서 파일 선택과 적용을 나눠 진행했다. 오프라인과 SDK 대역의 100문항을 함께 열고 `대화-04`의 답변 차이를 읽은 뒤 메모 작성과 다운로드 이벤트를 확인했다. 내려받은 파일 내용까지 다시 읽지는 않았다. 마지막 문구 변경 후 배포한 두 JSON은 동일 프런트엔드 판독기로 다시 대조했다.

## 실패와 조치

- 첫 전체 실행에서 1,257개 통과와 2개 실패가 있었다. 두 실패 모두 ‘전날’ 분기에서 변수 초기화 전에 후보를 읽은 문제였다. 순서를 수정하고 해당 회귀를 통과했다.
- 후속 전체 실행에서 1,265개 통과와 1개 실패가 있었다. 새 테스트가 오늘 사건 2건을 오늘 경보 수로 잘못 사용했다. 합성 자료 생성 시 사건과 별개로 경보 한 건이 더 생긴다. 수정된 테스트는 응답을 읽기 전에 DB에서 오늘 경보 3건, 어제 경보 1건, 오늘 사건 2건을 별도로 확인한다. 비교할 로그가 부족하면 증감을 단정하지 않는지도 검사한다.
- 100문항의 중간 실패와 사람 검토가 필요한 부분은 [평가 기록](model_quality_benchmark.md)에 정리했다.

## 설치본과 기존 측정

`validation.windows_update`로 `4a3166c` 기반 임시 설치에서 PR #25와 V2로 각각 전환했다. 두 번 모두 미리보기, 잠금, 백업, 격리 복원, 교체 후 실패 주입과 복구, 정상 롤백과 재적용을 통과했다. 스키마 5 → 6 → 7 전환 후 기존 행·메모, 사건·변경 기록, 장비 메모, 읽기 위치, 프로필, 임시 바로가기와 이전 버전의 이력 열기를 확인했다. 실제 사용자의 설치본은 이 절차의 대상에 포함하지 않았다.

수집기는 수정하지 않았다. `3577cae`의 [Windows 60분 결과](network_monitoring_20261229/README.md)를 수집기 참고값으로만 사용했다. 19,972행 중 19,870행 저장, 102행 제외, 누락·중복 0, 최대 메모리 63.7 MB, 전체 PC 기준 CPU 평균 0.646%였다. V2 대화와 동시 실행한 60분 측정, 외부 생성 품질, 실제 모델 지연·토큰·청구, 사용자의 설치본 교체는 미검증이다.
