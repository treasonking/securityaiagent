import assert from "node:assert/strict";
import { test } from "node:test";
import { bytes, customRange, fileFormat, layout, nearest, rate, restoreTab, segments, ticks } from "../src/network/net.js";
import { selectionKey } from "../src/workspace.js";

test("missing measurements are never shown as zero", () => {
  assert.equal(bytes(null), "확인 불가");
  assert.equal(rate(undefined), "측정 전");
  assert.equal(bytes(0), "0 B");
  assert.equal(bytes(1500), "1.50 KB");
  assert.equal(rate(25_000_000), "25.0 MB/s");
});

test("collection gaps split a line instead of being bridged", () => {
  const points = [0, 5, 10, 60, 65].map(t => ({ t, rx: t }));
  assert.deepEqual(segments(points, "rx", 5).map(p => p.map(q => q.t)), [[0, 5, 10], [60, 65]]);
  points[1].rx = null;
  assert.deepEqual(segments(points, "rx", 5).map(p => p.length), [1, 1, 2]);
  assert.deepEqual(segments([], "rx", 5), []);
});

test("axis starts at zero, covers the maximum and stays short", () => {
  for (const max of [0.3, 1, 7, 99, 100, 1234, 8.6e9]) {
    const scale = ticks(max);
    assert.equal(scale[0], 0);
    assert.ok(scale.at(-1) >= max && scale.length <= 6 && scale.at(-1) < max * 3.5, `${max}: ${scale}`);
  }
  assert.deepEqual(ticks(0), [0, 1]);
  assert.ok(ticks(2, true).every(Number.isInteger));
});

test("custom ranges are bounded", () => {
  assert.ok(customRange("", "").error);
  assert.ok(customRange("2026-12-29T10:00", "2026-12-29T09:00").error);
  assert.ok(customRange("2026-10-01T00:00", "2026-12-29T09:00").error);
  const ok = customRange("2026-12-29T09:00", "2026-12-29T10:00");
  assert.equal(ok.end - ok.start, 3600);
});

test("topology positions are stable, separate and grouped", () => {
  const nodes = Array.from({ length: 23 }, (_, i) => ({ id: "ast_" + i, name: "장비 " + i, kind: i ? "asset" : "local", group: i % 3 ? "사무실" : null, managed: i % 2 === 0 }));
  nodes.push({ id: "external", name: "외부", kind: "external", group: null, managed: false });
  const first = layout(nodes, 900), again = layout([...nodes].reverse(), 900);
  assert.deepEqual(first, again);
  assert.deepEqual(new Set(first.boxes.map(b => b.name)), new Set(["외부", "사무실", "그룹 미확인"]));
  const spots = Object.values(first.place).map(p => p.x + "|" + p.y);
  assert.equal(new Set(spots).size, nodes.length);
  for (const box of first.boxes) assert.ok(box.x >= 0 && box.x + box.w <= 900 && box.y + box.h <= first.height);
  assert.ok(Object.values(layout(nodes, 360).place).every(p => p.x > 0 && p.x < 360));
});

test("stored view and picked monitoring alert are explicit", () => {
  assert.equal(restoreTab("alerts"), "alerts");
  for (const bad of [null, "nope", "constructor", "__proto__"]) assert.equal(restoreTab(bad), "overview");
  assert.equal(selectionKey([], null, [], "alr_0123456789abcdef").monitoring, "alr_0123456789abcdef");
  assert.equal("monitoring" in selectionKey([], null, [], null), false);
  assert.equal(nearest([], 3), null);
  assert.equal(nearest([{ t: 1 }, { t: 9 }], 7).t, 9);
  assert.deepEqual(["a.CSV", "conn.log", "assets.json"].map(fileFormat), ["csv", "zeek", "json"]);
});
