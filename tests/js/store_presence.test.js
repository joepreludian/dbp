"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const { createWorld } = require("./harness.js");

const PARENT = "http://localhost:5001";
const ORIGIN = { host: "box", folder: "f", path: "/f", repo: null, branch: "main" };
const O2 = { host: "other", folder: "g", path: "/g", repo: "r", branch: "dev" };
const NEW_ID = /^[0-9a-f]{24}$/;

async function setup() {
  const world = createWorld({ hostname: "localhost" });
  const A = world.open({ key: "KEY", parentOrigin: PARENT });
  const B = world.open({ key: "KEY", parentOrigin: PARENT });
  await A.ready;
  await B.ready;
  await A.call("open", { id: "a" });
  await B.call("open", { id: "b" });
  return { world, A, B };
}

function save(frame, text) {
  return frame.call("save", { text, origin: ORIGIN });
}

function seed(world, id, text, updated, origin) {
  world.storage.set(`bp:draft:${id}`, JSON.stringify({ v: 1, id, text, updated, origin }));
}

function stored(world, id) {
  const raw = world.storage.get(`bp:draft:${id}`);
  return raw === undefined ? undefined : JSON.parse(raw);
}

function lastOwn(frame) {
  const owns = frame.pushes.filter((p) => Object.prototype.hasOwnProperty.call(p, "own"));
  return owns[owns.length - 1];
}

function lastOthers(frame) {
  const pushes = frame.pushes.filter((p) => p.others);
  return pushes[pushes.length - 1];
}

test("an entry held by another open page is marked held", async () => {
  const { A, B } = await setup();
  await save(A, "hello");
  const reply = await B.call("list");
  assert.equal(reply.others[0].id, "a");
  assert.equal(reply.others[0].held, true);
});

test("release drops the hold", async () => {
  const { world, A, B } = await setup();
  await save(A, "hello");
  assert.equal((await A.call("release")).ok, true);
  const reply = await B.call("list");
  assert.equal(reply.others[0].id, "a");
  assert.equal(reply.others[0].held, false);
  assert.equal(world.storage.has("bp:draft:a"), true);
});

test("closing the page drops the hold", async () => {
  const { A, B } = await setup();
  await save(A, "hello");
  A.close();
  const reply = await B.call("list");
  assert.equal(reply.others[0].held, false);
});

test("a page that vanished without saying goodbye is not a holder", async () => {
  const { world, A, B } = await setup();
  await save(A, "hello");
  world.kill(A);
  const reply = await B.call("list");
  assert.equal(reply.others[0].held, false);
});

test("remove skips held entries", async () => {
  const { world, A, B } = await setup();
  await save(A, "hello");
  const reply = await B.call("remove", { ids: ["a"] });
  assert.equal(reply.ok, true);
  assert.deepEqual(reply.removed, []);
  assert.equal(world.storage.has("bp:draft:a"), true);
  assert.equal(reply.others[0].held, true);
});

test("take moves the row into the own slot", async () => {
  const { world, B } = await setup();
  seed(world, "c", "from c", 5, O2);
  const reply = await B.call("take", { from: "c" });
  assert.equal(reply.ok, true);
  assert.deepEqual(reply.entry, { v: 1, id: "b", text: "from c", updated: 5, origin: O2 });
  assert.equal(world.storage.has("bp:draft:c"), false);
  assert.deepEqual(stored(world, "b"), reply.entry);
  assert.deepEqual(reply.others, []);
});

test("take parks the current own text under a new id first", async () => {
  const { world, B } = await setup();
  world.now = 7;
  await save(B, "mine");
  seed(world, "c", "from c", 5, O2);
  const reply = await B.call("take", { from: "c" });
  assert.equal(reply.ok, true);
  assert.equal(reply.others.length, 1);
  const parked = reply.others[0];
  assert.equal(parked.title, "mine");
  assert.equal(parked.updated, 7);
  assert.notEqual(parked.id, "b");
  assert.notEqual(parked.id, "c");
  assert.match(parked.id, NEW_ID);
  assert.equal(stored(world, parked.id).text, "mine");
  assert.equal(stored(world, "b").text, "from c");
});

test("take of a held row is refused and changes nothing", async () => {
  const { world, A, B } = await setup();
  await save(A, "hello");
  await save(B, "mine");
  const before = new Map(world.storage);
  const reply = await B.call("take", { from: "a" });
  assert.equal(reply.ok, false);
  assert.equal(reply.error, "held");
  assert.ok(Array.isArray(reply.others));
  assert.deepEqual(world.storage, before);
});

test("take of a missing row is refused", async () => {
  const { B } = await setup();
  const reply = await B.call("take", { from: "nope" });
  assert.equal(reply.ok, false);
  assert.equal(reply.error, "gone");
  assert.ok(Array.isArray(reply.others));
});

test("park re-keys the own entry", async () => {
  const { world, B } = await setup();
  await save(B, "mine");
  const reply = await B.call("park");
  assert.equal(reply.ok, true);
  assert.match(reply.parked, NEW_ID);
  assert.equal(world.storage.has("bp:draft:b"), false);
  assert.equal(reply.others[0].id, reply.parked);
  assert.equal(stored(world, reply.parked).text, "mine");
  const again = await B.call("park");
  assert.equal(again.ok, true);
  assert.equal(again.parked, null);
});

test("two pages on the same id see each other's edits at once", async () => {
  const { world, A } = await setup();
  const A2 = world.open({ key: "KEY", parentOrigin: PARENT });
  await A2.ready;
  await A2.call("open", { id: "a" });
  await save(A, "v2");
  await world.settle();
  assert.equal(lastOwn(A2).own.text, "v2");
  await save(A, "");
  await world.settle();
  assert.equal(lastOwn(A2).own, null);
});

test("a page does not get an own push for its own save", async () => {
  const { world, A } = await setup();
  await save(A, "hello");
  await world.settle();
  assert.equal(lastOwn(A), undefined);
});

test("changes in other entries arrive as one coalesced push", async () => {
  const { world, A, B } = await setup();
  await world.settle();
  B.pushes.length = 0;
  const texts = ["1", "22", "333", "4444", "55555"];
  await Promise.all(texts.map((t) => save(A, t)));
  await world.settle();
  const pushes = B.pushes.filter((p) => p.others);
  assert.equal(pushes.length, 1);
  assert.equal(pushes[0].others[0].size, 5);
  assert.equal(pushes[0].others[0].held, true);
});

test("a save that lands during a roll call is in the reply", async () => {
  const { B } = await setup();
  await save(B, "old");
  const listing = B.call("list");
  const saving = save(B, "newer");
  const [reply] = await Promise.all([listing, saving]);
  assert.equal(reply.own.text, "newer");
});

test("a page closing triggers a push that clears held", async () => {
  const { world, A, B } = await setup();
  await save(A, "hello");
  await world.settle();
  B.pushes.length = 0;
  A.close();
  await world.settle();
  const push = lastOthers(B);
  assert.ok(push);
  assert.equal(push.others[0].id, "a");
  assert.equal(push.others[0].held, false);
});

test("pushes go to the parent's exact origin", async () => {
  const { world, A, B } = await setup();
  await save(A, "hello");
  await world.settle();
  assert.ok(B.pushes.length > 0);
  assert.ok(B.targets.length > 1);
  for (const target of B.targets.slice(1)) assert.equal(target, PARENT);
});
