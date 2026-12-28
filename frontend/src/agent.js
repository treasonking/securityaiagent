export function active(status) {
  return ["planning", "reading", "writing"].includes(status);
}

export function replaceJob(jobs, job) {
  return [...jobs.filter(row => row.id !== job.id), job].slice(-8);
}

// Local export is restricted to server-owned observations. Never export the prompt or the upload.
export function memo(job) {
  if (!["done", "held"].includes(job.status)) throw new Error("미완료");
  return ["# 개발자 검토 메모", "", job.status === "held" ? "판정 보류" : "내부 검토용",
    "", "## 조회한 자료", ...job.steps.map(s => "- " + s.name + " · " + s.summary),
    "", "## 해석 범위", "저장된 관측과 선택한 표기만 확인했습니다. 추가 확인 후 공유하세요."].join("\n");
}
