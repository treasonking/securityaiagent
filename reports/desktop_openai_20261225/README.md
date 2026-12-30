# Windows 바로가기에서 경보 한 건 조사하기

2026-12-25에 `main`의 PR #19 병합 커밋 `f87194ecd5f50a76bfc3bca9f8780802f715c466`에 이 브랜치의 데스크톱 변경을 추가해 검증했다. 기존 Windows 바로가기와 이력 DB를 사용했다. 실행 파일과 DB를 먼저 백업했고, 갱신한 소스와 빌드 파일 14개를 설치본과 바이트 단위로 대조했다.

## 실제 Windows 및 Chrome

기존 바로가기로 시작해 로컬 서버의 health와 새 화면을 확인했다. 실행 창에서 발급한 로그인 키로 인증한 뒤 **분석 이력 → 혼합 샘플 → 02 반복 인증 실패 후 로그인 성공 → 이 경보 조사**를 열었다. 새 분석과 메모는 만들지 않았다.

| 동작 | 관측 결과 |
| --- | --- |
| 기본 선택으로 ‘왜 경보가 떴어?’ | 저장 기록 기반 설명 · 모델 호출 없음 |
| ‘이걸 계정 탈취로 판단해도 돼?’ 입력 후 OpenAI · gpt-4.1-mini를 명시적으로 선택하고 전송 | 실제 OpenAI 응답 1건. 판단 한계를 먼저 표시했다. 실패 3회와 마지막 실패 10초 후 성공만으로 본인의 재시도와 타인의 로그인을 구분할 수 없다고 설명했다. |
| 답변의 L4 선택 | 같은 항목에서 ‘인용 근거 4번 · L4’ 강조 |
| 선택을 바꾸지 않고 ‘어떤 근거가 있어?’ | 오프라인 기본값으로 돌아와 모델 호출 없음 표시 |
| 새로고침 후 기존 메모 열기 | 같은 항목과 저장한 답변, L1~L4 인용 복원 |
| 로그아웃 후 실행 창에서 서버 종료 | 실행 창이 닫히고 8766 포트가 해제됨 |

검증 전후 바로가기의 SHA-256이 같았다. SQLite `quick_check`는 `ok`였다. 백업과 행 단위로 대조한 분석, 경보·보류, 근거 페이지, 메모가 모두 일치했다. 로그인과 로그아웃으로 세션 테이블만 달라졌다.

## 자동화 검증

- 관련 백엔드 테스트 33개 통과. Windows DPAPI의 저장·교체, 키가 없거나 손상된 경우, 인증·CSRF 거절, 명시적 요청의 키 읽기와 호출 횟수, 재시작 후 메모 복원을 확인했다.
- 전체 pytest 1,061개 통과, 하위 검사 8개 통과, 경고 40개. 경고는 Pydantic 설정 타입과 MCP 클라이언트 사용 중단 안내다.
- 프런트엔드 테스트 33개 통과, production build 성공.

```powershell
.\.venv\Scripts\python.exe -X utf8 -m pytest -q tests/test_desktop_openai.py tests/test_desktop_offline_logs.py tests/test_investigation_sdk.py tests/test_log_investigation.py tests/test_offline_logs_api.py
.\.venv\Scripts\python.exe -X utf8 -m pytest -q
npm --prefix frontend test
npm --prefix frontend run build
```

모델 입력의 필드와 호출 횟수는 테스트에서 SDK의 HTTP 전송을 가로채 검사했다. 질문 유형, 보류 여부, 근거 수, 임시 참조만 넣었고 원문 질문의 표식과 실제 계정·근거 ID는 포함하지 않았다. 실제 Chrome 검증은 모델 선택, 응답, 인용 이동, 기본값 복귀를 확인했다. 실제 TLS 통신을 복호화하거나 결제 내역을 조회하지 않았다. 외부 모델의 역할은 설명할 초점을 고르는 데 한정하며 사실과 인용은 서버가 저장 기록에서 구성한다.
