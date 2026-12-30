export function modelFailure(code) {
  const message = new Map([
    ["OPENAI_CONFIGURATION", "서버의 OpenAI 키와 사용자 지정 헤더 설정을 확인하세요."],
    ["OPENAI_AUTH", "OpenAI 인증에 실패했습니다. 서버의 API 키를 확인하세요."],
    ["OPENAI_PERMISSION", "서버의 OpenAI 프로젝트와 모델 접근 권한을 확인하세요."],
    ["OPENAI_MODEL", "서버에 지정한 OpenAI 모델을 사용할 수 없습니다."],
    ["OPENAI_LIMIT", "OpenAI 요청 한도 또는 사용 가능 잔액을 확인하세요."],
    ["OPENAI_TIMEOUT", "OpenAI 응답 시간이 초과됐습니다."],
  ]).get(code) ?? "OpenAI 요청을 완료하지 못했습니다.";
  return message + " 자동으로 재시도하지 않았습니다. 저장 기록 기반 설명을 사용할 수 있습니다.";
}

export function sameFinding(cursor, source) {
  return cursor.id === source.analysis_id && cursor.section === source.section && cursor.number === source.number;
}

export function citedPosition(cursor, page, ref) {
  if (!ref || !sameFinding(cursor, ref) || !sameFinding(cursor, page)
    || ref.page !== cursor.evidencePage || ref.page !== page.page
    || !Number.isInteger(ref.position) || ref.position < 1 || ref.position > page.event_ids.length
    || page.event_ids[ref.position - 1] !== ref.event_id) return null;
  return ref.position;
}

// Each mounted finding owns a separate gate. Older replies can never replace newer selections.
export function latestRequest() {
  let current = 0;
  return {
    invalidate() { current++; },
    async run(task, accept, reject) {
      const request = ++current;
      try {
        const value = await task();
        if (current === request) accept(value);
      } catch (error) {
        if (current === request) reject(error);
      }
    },
  };
}

// Only send coordinates and a server revision. Context and evidence stay server-owned.
export function promptCommand(scope, revision, method, question) {
  const text = question.trim();
  if (!["records", "openai"].includes(method) || !text || !revision) {
    throw new Error("먼저 현재 대화와 전송 방식을 확인하세요.");
  }
  const target = scope.workspace === true ? {...scope, runs:[...scope.runs]} : "runs" in scope ? {runs: [...scope.runs]} :
    {analysis_id: scope.analysis_id, section: scope.section, number: scope.number, page: scope.page};
  return {
    action: "ask", scope: target, revision,
    prompt: {method, question: text, page: target.page ?? 1},
  };
}
