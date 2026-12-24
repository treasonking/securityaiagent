export type Section = "alerts" | "deferred";
export type Cursor = { id: string; section: Section; page: number; number: number; evidencePage: number };
type Analysis = { analysis_id: string; status: string; summary: { alerts: number; deferred: number; total_lines: number } };
export function selection(id: string, section?: Section, page?: number, number?: number, evidencePage?: number): Cursor;
export function restoreLog(value: string | null): Cursor | null;
export function firstFinding(row: Analysis): Cursor;
export function logNotice(row: Analysis): string;
