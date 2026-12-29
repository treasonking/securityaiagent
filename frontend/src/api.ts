import { modelFailure } from "./investigation.js";

export type Conversation = {
  conversation_id: string;
  title: string;
  created_at: string;
};

export type Message = {
  message_id: string;
  role: "user" | "assistant" | "system";
  content: string;
  created_at: string;
};

export type Evidence = {
  evidence_id: string;
  purpose: string;
  method: string;
  path: string;
  status_code: number;
  account_ref: string;
  synthetic_document_marker: string | null;
  server_observation: string;
};

export type ScenarioId = "access-control" | "access-control-http";

export type RunReport = {
  scope_policy?: { profile_id: string; revision: number; snapshot_sha256: string; effective_limits: Record<string, number> } | null;
  verification_basis?: "http_observation" | "target_log_correlated" | "pending_target_log";
  run_id: string;
  status: string;
  verdict: "VULNERABLE" | "BLOCKED_BY_ACCESS_CONTROL" | "INCONCLUSIVE";
  mode: string;
  provider_mode: string;
  tool_transport: string;
  environment: Record<string, string>;
  finding_candidates: Array<{ finding_type: "cross_account_document_access"; rationale: string; source: string }>;
  verified_findings: Array<{ finding_type: string; verdict: string; reason: string }>;
  warnings: string[];
  recommendations: string[];
};

export type RunState = {
  run_id: string;
  status: string;
  tool_transport: string;
  report: RunReport | null;
};

export type AppConfig = {
  offline_logs: { max_bytes: number; standalone: boolean; investigation_model: boolean; desktop_model?: string | null; network?: boolean } | null;
  workflow: string;
  providers: Record<"mock" | "openai", { configured: boolean; verified: boolean }>;
  transports: string[];
};

export type RunEvent = {
  run_id: string;
  event_id: number;
  event_type: string;
  payload: Record<string, unknown>;
};

let csrfToken = "";

async function parse<T>(response: Response): Promise<T> {
  if (!response.ok) {
    const message = await response.text();
    throw new Error(`${response.status}: ${message}`);
  }
  return response.json() as Promise<T>;
}

export async function authenticateSession(accessToken: string): Promise<void> {
  const response = await fetch("/api/session", {
    method: "POST",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ access_token: accessToken }),
  });
  const data = await parse<{ csrf_token: string }>(response);
  csrfToken = data.csrf_token;
}

export async function restoreSession(): Promise<void> {
  const response = await fetch("/api/session", { credentials: "same-origin" });
  const data = await parse<{ csrf_token: string }>(response);
  csrfToken = data.csrf_token;
}

export async function logoutSession(): Promise<void> {
  const response = await fetch("/api/session", {
    method: "DELETE",
    credentials: "same-origin",
    headers: writeHeaders(),
  });
  await parse(response);
  csrfToken = "";
}

export function writeHeaders(): HeadersInit {
  return { "Content-Type": "application/json", "X-CSRF-Token": csrfToken };
}

export async function investigationRequest<T>(path: string, body?: unknown): Promise<T> {
  const response = await fetch("/api/offline-logs" + path, {
    credentials: "same-origin", cache: "no-store",
    ...(body === undefined ? {} : { method: "POST", headers: writeHeaders(), body: JSON.stringify(body) }),
  });
  if (response.status === 401) throw new Error("다시 로그인하세요.");
  if (response.status === 409) {
    const reason = (await response.json().catch(() => null))?.detail;
    if (reason === "DIALOGUE_CHANGED") throw new Error("다른 요청 또는 설정 변경이 있습니다. 대화를 다시 조회하세요.");
    if (reason === "UNSUPPORTED_DETAIL") throw new Error("이 기록의 저장 형식에서는 관측값을 확인할 수 없습니다.");
    throw new Error("메모 또는 답변과 저장된 근거가 일치하지 않습니다. 항목을 다시 확인하세요.");
  }
  if (response.status === 502) throw new Error("모델 응답의 수치·형식·인용을 검증하지 못해 답변을 추가하지 않았습니다.");
  if (response.status === 503 || response.status === 504) {
    const error = await response.json().catch(() => null);
    throw new Error(modelFailure(error?.detail));
  }
  if (!response.ok) throw new Error("선택한 항목과 요청 내용을 확인하세요.");
  return response.json();
}

export async function logRequest<T>(path: string, upload?: File | "exercise" | "normal" | "linked"): Promise<T> {
  const response = await fetch("/api/offline-logs" + path, {
    credentials: "same-origin",
    cache: "no-store",
    ...(upload !== undefined ? {
      method: "POST",
      headers: { ...writeHeaders(), "Content-Type": "application/x-ndjson" },
      body: typeof upload === "string" ? undefined : upload,
    } : {}),
  });
  if (response.status === 401) throw new Error("로그인 시간이 지났습니다. 페이지를 새로고침하세요.");
  if (response.status === 413) throw new Error("업로드 한도를 초과했습니다. 더 작은 파일을 선택하세요.");
  if (response.status === 409) throw new Error("다른 분석이 진행 중입니다. 잠시 후 다시 시도하세요.");
  if (!response.ok) throw new Error(upload !== undefined
    ? "분석 요청을 완료하지 못했습니다. 이력을 먼저 확인하세요."
    : "저장된 결과를 불러오지 못했습니다.");
  return response.json();
}

export async function getConfig(): Promise<AppConfig> {
  const response = await fetch("/api/config", { credentials: "same-origin" });
  return parse<AppConfig>(response);
}

export async function listConversations(): Promise<Conversation[]> {
  const response = await fetch("/api/conversations", { credentials: "same-origin" });
  return (await parse<{ conversations: Conversation[] }>(response)).conversations;
}

export async function createConversation(): Promise<Conversation> {
  const response = await fetch("/api/conversations", {
    method: "POST",
    credentials: "same-origin",
    headers: writeHeaders(),
    body: JSON.stringify({ title: "접근 통제 검증" }),
  });
  return parse<Conversation>(response);
}

export async function listMessages(conversationId: string): Promise<Message[]> {
  const response = await fetch(`/api/conversations/${encodeURIComponent(conversationId)}/messages`, {
    credentials: "same-origin",
  });
  return (await parse<{ messages: Message[] }>(response)).messages;
}

export async function listRuns(conversationId: string): Promise<RunState[]> {
  const response = await fetch(`/api/conversations/${encodeURIComponent(conversationId)}/runs`, {
    credentials: "same-origin",
  });
  return (await parse<{ runs: RunState[] }>(response)).runs;
}

export async function submitMessage(
  conversationId: string,
  message: string,
  transport: "function" | "mcp",
  provider: "mock" | "openai",
  scenario: ScenarioId = "access-control",
): Promise<{ run_id: string }> {
  const response = await fetch(`/api/conversations/${encodeURIComponent(conversationId)}/messages`, {
    method: "POST",
    credentials: "same-origin",
    headers: writeHeaders(),
    body: JSON.stringify({
      message,
      scenario_id: scenario,
      target_id: "lab-web",
      provider,
      tool_transport: transport,
    }),
  });
  return parse<{ run_id: string }>(response);
}

export async function getRun(runId: string): Promise<RunState> {
  const response = await fetch(`/api/runs/${encodeURIComponent(runId)}`, { credentials: "same-origin" });
  return parse<RunState>(response);
}

export async function getEvidence(runId: string): Promise<Evidence[]> {
  const response = await fetch(`/api/runs/${encodeURIComponent(runId)}/evidence`, {
    credentials: "same-origin",
  });
  return (await parse<{ evidence: Evidence[] }>(response)).evidence;
}

export async function getEventLog(runId: string): Promise<RunEvent[]> {
  const response = await fetch(`/api/runs/${encodeURIComponent(runId)}/event-log`, {
    credentials: "same-origin",
  });
  return (await parse<{ events: RunEvent[] }>(response)).events;
}

export async function cancelRun(runId: string): Promise<void> {
  const response = await fetch(`/api/runs/${encodeURIComponent(runId)}/cancel`, {
    method: "POST",
    credentials: "same-origin",
    headers: writeHeaders(),
    body: "{}",
  });
  await parse(response);
}
