"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const { createWorld } = require("./harness.js");

const PARENT = "http://localhost:5001";
const ORIGIN = { host: "box", folder: "f", path: "/f", repo: null, branch: "main" };

function setup() {
  const world = createWorld({ hostname: "localhost" });
  const frame = world.open({ key: "KEY", parentOrigin: PARENT });
  return { world, frame };
}

function seed(world, id, text, updated) {
  world.storage.set(`bp:draft:${id}`, JSON.stringify({ v: 1, id, text, updated, origin: ORIGIN }));
}

test("ready carries only the protocol version", async () => {
  const { frame } = setup();
  assert.deepEqual(await frame.ready, { bp: "store", type: "ready", v: 1 });
});

test("replies go to the parent's exact origin", async () => {
  const { frame } = setup();
  await frame.ready;
  await frame.call("open", { id: "a" });
  assert.ok(frame.targets.length > 1);
  for (const target of frame.targets.slice(1)) assert.equal(target, PARENT);
});

test("a request without the key gets no answer", async () => {
  const { world, frame } = setup();
  await frame.ready;
  await assert.rejects(frame.call("open", { id: "a" }, { key: "WRONG" }));
  assert.equal(world.storage.size, 0);
});

test("a request from another host name gets no answer", async () => {
  const { world, frame } = setup();
  await frame.ready;
  const foreign = { origin: "http://127.0.0.1:5001" };
  await assert.rejects(frame.call("open", { id: "a" }, foreign));
  await assert.rejects(frame.call("save", { text: "hello", origin: ORIGIN }, foreign));
  assert.deepEqual(frame.targets, ["*"]);
  assert.equal(world.storage.size, 0);
});

test("a request not from the parent gets no answer", async () => {
  const { frame } = setup();
  await frame.ready;
  await assert.rejects(frame.call("open", { id: "a" }, { fromParent: false }));
});

test("garbage messages are ignored", async () => {
  const { frame } = setup();
  await frame.ready;
  frame.post(null);
  frame.post("x");
  frame.post(42);
  frame.post({ bp: "store" });
  frame.post({ bp: "store", key: "KEY" });
  const reply = await frame.call("open", { id: "a" });
  assert.equal(reply.ok, true);
});

test("an unknown op is refused", async () => {
  const { frame } = setup();
  await frame.ready;
  const reply = await frame.call("explode", {});
  assert.equal(reply.ok, false);
  assert.equal(reply.error, "op");
});

test("save writes one entry under bp:draft:<id>", async () => {
  const { world, frame } = setup();
  await frame.ready;
  await frame.call("open", { id: "a" });
  world.now = 1000;
  const reply = await frame.call("save", { text: "hello", origin: ORIGIN });
  assert.equal(reply.ok, true);
  assert.equal(world.storage.size, 1);
  assert.deepEqual(JSON.parse(world.storage.get("bp:draft:a")), {
    v: 1, id: "a", text: "hello", updated: 1000, origin: ORIGIN,
  });
});

test("saving blank text removes the entry", async () => {
  const { world, frame } = setup();
  await frame.ready;
  await frame.call("open", { id: "a" });
  for (const blank of ["", "  \n\t"]) {
    await frame.call("save", { text: "something", origin: ORIGIN });
    assert.equal(world.storage.has("bp:draft:a"), true);
    const reply = await frame.call("save", { text: blank, origin: ORIGIN });
    assert.equal(reply.ok, true);
    assert.equal(world.storage.has("bp:draft:a"), false);
  }
});

test("open returns the own entry and the others, newest first", async () => {
  const { world, frame } = setup();
  seed(world, "b", "bee", 1);
  seed(world, "c", "sea", 3);
  seed(world, "a", "ay", 2);
  await frame.ready;
  const reply = await frame.call("open", { id: "a" });
  assert.equal(reply.ok, true);
  assert.equal(reply.own.text, "ay");
  assert.deepEqual(reply.others.map((o) => o.id), ["c", "b"]);
});

test("summaries never carry the text", async () => {
  const { world, frame } = setup();
  seed(world, "b", "bee text", 1);
  seed(world, "c", "sea", 3);
  await frame.ready;
  const reply = await frame.call("open", { id: "a" });
  assert.equal(reply.others.length, 2);
  const texts = { b: "bee text", c: "sea" };
  for (const o of reply.others) {
    assert.deepEqual(Object.keys(o).sort(), ["held", "id", "origin", "size", "title", "updated"]);
    assert.equal(o.size, texts[o.id].length);
    assert.equal(o.held, false);
  }
});

test("list returns the same shape after a save", async () => {
  const { world, frame } = setup();
  seed(world, "b", "bee", 1);
  await frame.ready;
  await frame.call("open", { id: "a" });
  await frame.call("save", { text: "saved text", origin: ORIGIN });
  const reply = await frame.call("list");
  assert.equal(reply.ok, true);
  assert.equal(reply.own.text, "saved text");
  assert.deepEqual(reply.others.map((o) => o.id), ["b"]);
});

test("broken or foreign entries are not listed and not touched", async () => {
  const { world, frame } = setup();
  const values = {
    "bp:draft:x": "{not json",
    "bp:draft:y": JSON.stringify({ v: 2, id: "y", text: "t", updated: 1, origin: ORIGIN }),
    "bp:draft:z": "null",
    "other:key": "1",
  };
  for (const [k, v] of Object.entries(values)) world.storage.set(k, v);
  await frame.ready;
  const opened = await frame.call("open", { id: "a" });
  assert.deepEqual(opened.others, []);
  const removed = await frame.call("remove", { ids: ["x", "y", "z"] });
  assert.equal(removed.ok, true);
  assert.deepEqual(removed.removed, []);
  for (const [k, v] of Object.entries(values)) assert.equal(world.storage.get(k), v);
});

test("remove deletes the given ids and reports what is left", async () => {
  const { world, frame } = setup();
  seed(world, "b", "bee", 1);
  seed(world, "c", "sea", 2);
  await frame.ready;
  await frame.call("open", { id: "a" });
  const reply = await frame.call("remove", { ids: ["b", "nope"] });
  assert.equal(reply.ok, true);
  assert.deepEqual(reply.removed, ["b"]);
  assert.deepEqual(reply.others.map((o) => o.id), ["c"]);
  assert.equal(world.storage.has("bp:draft:b"), false);
});

test("a refused write is reported", async () => {
  const { world, frame } = setup();
  await frame.ready;
  await frame.call("open", { id: "a" });
  world.failWrites = "QuotaExceededError";
  assert.deepEqual(
    pick(await frame.call("save", { text: "x", origin: ORIGIN })),
    { ok: false, error: "quota" },
  );
  world.failWrites = "SecurityError";
  assert.deepEqual(
    pick(await frame.call("save", { text: "x", origin: ORIGIN })),
    { ok: false, error: "blocked" },
  );
  world.failWrites = null;
  assert.equal((await frame.call("save", { text: "x", origin: ORIGIN })).ok, true);
});

function pick(reply) {
  return { ok: reply.ok, error: reply.error };
}

const TITLES = [
  ["# Title\nbody", "Title"],
  ["\n\n   > quoted line\nmore", "quoted line"],
  ["- item one", "item one"],
  ["* item", "item"],
  ["12. step twelve", "step twelve"],
  ["> - ## nested", "nested"],
  ["#### \n---\nreal text", "---"],
  ["#\n##\n", "#"],
  ["line one\r\nline two", "line one"],
  ["   padded   ", "padded"],
];

async function titleOf(text) {
  const world = createWorld({ hostname: "localhost" });
  const writer = world.open({ key: "KEY", parentOrigin: PARENT });
  const reader = world.open({ key: "KEY", parentOrigin: PARENT });
  await writer.ready;
  await reader.ready;
  await writer.call("open", { id: "w" });
  assert.equal((await writer.call("save", { text, origin: ORIGIN })).ok, true);
  const reply = await reader.call("open", { id: "r" });
  assert.equal(reply.others.length, 1);
  return reply.others[0].title;
}

test("titles", async () => {
  for (const [text, expected] of TITLES) {
    assert.equal(await titleOf(text), expected, JSON.stringify(text));
  }
  const title = await titleOf("😀".repeat(250));
  assert.equal(Array.from(title).length, 200);
  assert.equal(title, title.toWellFormed());
});
