import type { Cursor, Section } from "./log-selection.js";
export function modelFailure(code: unknown): string;

export type Scope = { analysis_id: string; section: Section; number: number };
export type Citation = Scope & { page: number; position: number; event_id: string };
export function sameFinding(cursor: Cursor, source: Scope): boolean;
export function citedPosition(cursor: Cursor, page: Scope & { page: number; event_ids: string[] },
  ref: Citation | null): number | null;
export function latestRequest(): {
  invalidate(): void;
  run<T>(task: () => Promise<T>, accept: (value: T) => void, reject: (error: unknown) => void): Promise<void>;
};

export function promptCommand(scope: (Scope & {page: number}) | {runs: string[]} | import("./workspace.js").Selection, revision: string,
  method: "records" | "openai", question: string): object;
