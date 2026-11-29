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

function deferred() {
  let resolve, reject;
  const promise = new Promise((res, rej) => { resolve = res; reject = rej; });
  return { promise, resolve, reject };
}
const tick = () => new Promise((r) => setImmediate(r));

function rig() {
  const sends = [], done = [], failed = [];
  const saver = lib.makeSaver(
    (text) => { const d = deferred(); sends.push({ text, d }); return d.promise; },
    (reply, text) => done.push([reply, text]),
    (text) => failed.push(text));
  return { saver, sends, done, failed };
}

test("makeSaver sends one at a time and the newest text wins", async () => {
  const { saver, sends, done } = rig();
  saver.push("a");
  saver.push("ab");
  saver.push("abc");
  assert.deepEqual(sends.map((s) => s.text), ["a"]);
  assert.equal(saver.busy(), true);
  sends[0].d.resolve({ ok: true });
  await tick();
  assert.deepEqual(sends.map((s) => s.text), ["a", "abc"]);
  sends[1].d.resolve({ ok: true });
  await saver.idle();
  assert.deepEqual(done, [[{ ok: true }, "a"], [{ ok: true }, "abc"]]);
  assert.equal(saver.busy(), false);
});

test("a burst of pushes costs two sends", async () => {
  const { saver, sends } = rig();
  for (let i = 0; i < 100; i++) saver.push("x".repeat(i + 1));
  sends[0].d.resolve({ ok: true });
  await tick();
  sends[1].d.resolve({ ok: true });
  await saver.idle();
  assert.equal(sends.length, 2);
  assert.equal(sends[1].text, "x".repeat(100));
});

test("the text already in flight is not sent twice", async () => {
  const { saver, sends } = rig();
  saver.push("same");
  saver.push("other");
  saver.push("same");
  sends[0].d.resolve({ ok: true });
  await saver.idle();
  assert.equal(sends.length, 1);
});

test("a failed send reports and the next push sends again", async () => {
  const { saver, sends, done, failed } = rig();
  saver.push("a");
  sends[0].d.reject(new Error("down"));
  await saver.idle();
  assert.deepEqual(failed, ["a"]);
  assert.deepEqual(done, []);
  saver.push("a");
  assert.equal(sends.length, 2);
  sends[1].d.resolve({ ok: true });
  await saver.idle();
});

test("idle resolves at once when nothing is in flight", async () => {
  await rig().saver.idle();
});

test("mirrorText follows only when this tab has no unsaved change", () => {
  assert.equal(lib.mirrorText("old", "old", "new"), "new");
  assert.equal(lib.mirrorText("", "", "new"), "new");
  assert.equal(lib.mirrorText("  \n", "", "new"), "new");
  assert.equal(lib.mirrorText("old", "old", ""), "");
  assert.equal(lib.mirrorText("typing here", "old", "new"), null);
  assert.equal(lib.mirrorText("same", "same", "same"), null);
});

test("firstStep decides the editor and the opening tab", () => {
  // The block runs in its own context: copy the result before a strict deep compare.
  const step = (...args) => ({ ...lib.firstStep(...args) });
  const own = { text: "stored", updated: 1 };
  const free = [{ id: "a", held: false }], locked = [{ id: "a", held: true }];
  assert.deepEqual(step(own, "", free), { editor: "fill", unsent: false });
  assert.deepEqual(step(own, "  ", []), { editor: "fill", unsent: false });
  assert.deepEqual(step(own, "stored", []), { editor: "keep", unsent: false });
  assert.deepEqual(step(own, "typed early", []), { editor: "park", unsent: false });
  assert.deepEqual(step(null, "typed early", free), { editor: "save", unsent: false });
  assert.deepEqual(step(null, "", free), { editor: "keep", unsent: true });
  assert.deepEqual(step(null, "", locked), { editor: "keep", unsent: false });
  assert.deepEqual(step(null, "", []), { editor: "keep", unsent: false });
});
