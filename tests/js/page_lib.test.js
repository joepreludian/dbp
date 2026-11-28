const { test } = require("node:test");
const assert = require("node:assert/strict");
const { loadPageLib } = require("./harness.js");
const lib = loadPageLib();
const at = (y, m, d, h, min) => new Date(y, m, d, h, min).getTime();

test("sizeLabel groups thousands", () => {
  assert.equal(lib.sizeLabel(642), "642 chars");
  assert.equal(lib.sizeLabel(1204), "1,204 chars");
  assert.equal(lib.sizeLabel(1234567), "1,234,567 chars");
});

test("whenLabel is local and relative to today", () => {
  const now = at(2026, 10, 28, 15, 0);
  assert.equal(lib.whenLabel(at(2026, 10, 28, 13, 2), now), "Today 13:02");
  assert.equal(lib.whenLabel(at(2026, 10, 28, 0, 0), now), "Today 00:00");
  assert.equal(lib.whenLabel(at(2026, 10, 27, 22, 47), now), "Yesterday 22:47");
  assert.equal(lib.whenLabel(at(2026, 10, 25, 9, 15), now), "Nov 25, 09:15");
  assert.equal(lib.whenLabel(at(2025, 11, 31, 23, 59), now), "Dec 31 2025, 23:59");
  assert.equal(lib.whenLabel(at(2026, 10, 30, 8, 5), at(2026, 11, 1, 9, 0)), "Yesterday 08:05");
  assert.equal(lib.whenLabel(at(2026, 11, 31, 23, 0), at(2027, 0, 1, 1, 0)), "Yesterday 23:00");
});

test("originLabel leaves out what is missing", () => {
  assert.equal(lib.originLabel({ host: "Jon-T", folder: "dbp", branch: "main" }), "Jon-T · dbp · main");
  assert.equal(lib.originLabel({ host: null, folder: "dbp", branch: null }), "dbp");
  assert.equal(lib.originLabel({}), "");
  assert.equal(lib.originLabel(null), "");
});

test("originTitle has the path and the repository", () => {
  assert.equal(lib.originTitle({ path: "/w/dbp", repo: "joepreludian/dbp" }), "/w/dbp · joepreludian/dbp");
  assert.equal(lib.originTitle({ path: "/w/dbp", repo: null }), "/w/dbp");
  assert.equal(lib.originTitle(null), "");
});
