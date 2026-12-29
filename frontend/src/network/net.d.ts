export type Tab = "overview" | "assets" | "traffic" | "alerts" | "cases" | "log" | "settings";
export const tabs: Record<Tab, string>;
export function restoreTab(value: string | null): Tab;
export function bytes(value: number | null | undefined): string;
export function rate(value: number | null | undefined): string;
export function count(value: number | null | undefined): string;
export function when(seconds: number | null | undefined): string;
export function axisTime(seconds: number, span: number): string;
export function ticks(max: number, whole?: boolean): number[];
export function segments<T extends { t: number }>(points: T[], key: string, step: number): T[][];
export function nearest<T extends { t: number }>(points: T[], t: number): T | null;
export function customRange(start: string, end: string): { start?: number; end?: number; error?: string };
export type Placed = { id: string; name: string; kind: string; group: string | null; managed: boolean };
export function layout(nodes: Placed[], width: number): {
  boxes: { name: string; x: number; y: number; w: number; h: number; count: number }[];
  place: Record<string, { x: number; y: number }>; height: number;
};
export function fileFormat(name: string): "csv" | "json" | "zeek";
