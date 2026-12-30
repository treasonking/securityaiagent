# 통합 병합 검토 · SecurityAI RC1

2026-12-30에 GitHub에서 상태를 읽고 원격 refs와 로컬 Git 그래프로 확인했다. 통합 후보는 `codex/unified-release-rc1`이며 base는 `main`이다. 기존 PR을 수정하거나 닫지 않았다.

| PR | 상태 | base / 조회 SHA 앞 10자리 | head / 전체 SHA |
|---|---|---|---|
| [#20](https://github.com/treasonking/securityaiagent/pull/20) | 열림 · Draft | `main` / `f87194ecd5` | `codex/llm-investigation-redesign` / `fdff84585e0999e413956e9793a17f723990ee2b` |
| [#21](https://github.com/treasonking/securityaiagent/pull/21) | 열림 · Draft | `codex/llm-investigation-redesign` / `fdff84585e` | `codex/integrated-security-assessment` / `5680e7f4cd80c89a6178cde603124df9a73531f8` |
| [#22](https://github.com/treasonking/securityaiagent/pull/22) | #21에 병합 | `codex/integrated-security-assessment` / `c851614d7a` | `codex/agent-orchestration-security-review` / `7cd10e90ecf4e43c607113d3068e9461525cb13f` |
| [#23](https://github.com/treasonking/securityaiagent/pull/23) | 열림 · Draft | `codex/integrated-security-assessment` / `5680e7f4cd` | `codex/intelligence-lab-integration` / `4a3166c5f7297571d7ffd61faf74085ffcb011a6` |
| [#24](https://github.com/treasonking/securityaiagent/pull/24) | 열림 · 검토 가능 | `codex/intelligence-lab-integration` / `4a3166c5f7` | `claude/network-monitoring` / `006118093b6c75e0bbe28c4a54315825284556d4` |
| [#25](https://github.com/treasonking/securityaiagent/pull/25) | 열림 · Draft | `claude/network-monitoring` / `006118093b` | `codex/incident-intelligence` / `c3c1c24f53cc41ae412e4858221c83f92068ba1e` |
| [#26](https://github.com/treasonking/securityaiagent/pull/26) | 열림 · Draft | `codex/incident-intelligence` / `c3c1c24f53` | `codex/ai-intelligence-v2` / `786328e7fefbb7300c768c29800e989127c11641` |

#22의 base SHA는 병합 당시 값이다. `5680e7f`의 첫 부모는 `c851614`, 둘째 부모는 `7cd10e9`다. #22를 다시 가져올 필요가 없다. #24는 Claude의 네트워크 모니터링, #25는 사건 관리와 보고서, #26은 기간·대화·모델 평가를 포함한다.

## 그래프와 트리

- 원격 `main`은 `f87194ecd5f50a76bfc3bca9f8780802f715c466`, tree `a969a3e7a4f55849b5120a102082c78c4d177d8a`다.
- #26 head `786328e7fefbb7300c768c29800e989127c11641`를 별도 worktree의 출발점으로 사용했다. 실사용 작업 폴더의 README와 미추적 작업은 건드리지 않았다.
- `git merge-base --is-ancestor`로 main과 각 head가 후보의 조상임을 확인했다. 각 head에서 후보로의 삭제 파일은 0개다. 원격 head 7개는 제출 전 재조회에서도 동일했다. 현재 main과 공통 조상이 main 자체이므로 별도 충돌 해소나 중복 cherry-pick이 필요하지 않다.
- 최종 실행·패키지 검증본 `4c62ab30aeea9d9a51a14eaff88dfbe5eabcb405`의 tree는 `6847ceae2d333249111e6055ed34bc25c0e95008`다. main에서 검증본까지 40커밋, 151파일(추가 126, 수정 25), 18,968줄 추가와 236줄 삭제다. 마지막 인계 커밋은 문서 5개와 합성 결과 JSON 3개만 추가한다. 인계 커밋과 전체 tree의 확정값은 PR 본문에 기록한다.

## 변경 검토

1. #20~#23에서 기존 로그인과 조회 흐름 위에 조사 대화, 저장 평가 조회, 제한된 도구 선택, 실습 결과 가져오기가 추가됐다. 모델을 통한 네트워크 범위 확대나 설치 작업은 RC1에 추가하지 않았다.
2. #24의 수집기·파서·OS 관측·트래픽 모니터와 자산 처리 파일은 그대로다. 이후 경보는 합성·실제 구분을 중복 억제 조건에 추가하고 ID 필터를 지원한다. API와 화면이 사건·기간·상세 이동을 연결하고 저장소는 스키마 7을 추가한다. 네트워크 회귀의 마이그레이션 검사는 기존 6과 신규 7의 순서를 함께 대조한다. 도구에서 내보내기 전에 사건 제목·설명·메모와 자산·경보 메모를 차단 대상에 추가했다.
3. #25~#26의 사건 이력, 연결·분리, 네트워크 보고서와 후속 대화 위에 RC1의 날짜·의도·자료 부족 처리, 예산 검사, 평가와 Windows 배포를 추가했다. #26에서 검증 소스까지 16개 파일이 바뀌었다. 기존 100문항과 수집 임계값은 그대로다.
4. main 대비 추가·변경 경로, 파일 크기와 내용을 검사했다. 환경 파일, DB, 로컬 키 프로필, 개인 로그, 서버 실행 폴더, 개인키와 일반적인 API 키·토큰 패턴을 확인했다. JSONL 한 건은 #26과 동일한 `offline_detection/samples/linked.jsonl`의 합성 4행이다. 최대 변경 파일은 기존 `reports/ai_intelligence_v2/offline.json` 약 150 KiB다. 기존 잠금 파일·정제 결과와 새 합성 결과는 포함하고, Windows ZIP·wheel·사용자 원본은 제외했다. 패턴 대조는 모든 형태의 비밀 탐지를 보장하지 않는다.

## 권장 결정

이 통합 Draft 한 건을 검토한 뒤 GitHub 필수 조건이 충족되고 main과 head가 그대로면 **Create a merge commit** 한 번으로 조상 관계를 유지할 수 있다. 병합 뒤에는 실제 merge tree와 이 PR의 tree를 비교하고 선행 PR의 최신 head 포함 여부를 다시 확인한다. main이 움직였거나 변경이 추가되면 먼저 새 차이를 검토한다. 이번 작업은 병합을 수행하지 않는다.

[검증 기록](rc1_integration_validation.md) · [모델 평가와 제한](rc1_model_benchmark.md) · [업데이트 및 복구](../docs/securityai_rc1_update_guide.md)
