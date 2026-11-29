// The write page's own script, run against a fake process: what it sends, when,
// and what it does with the answers. See harness.js for the stand-ins.
const { test } = require("node:test");
const assert = require("node:assert/strict");
const { loadPage, fakeProcess, row } = require("./harness.js");

async function open(proc, options) {
  const page = loadPage(Object.assign({ fetch: proc.fetch }, options));
  await page.settle();
  return page;
}

async function type(page, text) {
  page.type(text);
  await page.settle();
}

test("nothing is saved before the first list arrives; the text typed meanwhile is saved after it", async () => {
  const proc = fakeProcess();
  const release = proc.hold("/drafts");
  const page = await open(proc);
  await type(page, "typed early");
  assert.deepEqual(proc.sent("/draft"), []);
  release();
  await page.settle();
  assert.deepEqual(proc.sent("/draft").map((body) => body.text), ["typed early"]);
  assert.equal(page.js.saved, "typed early");
});

test("the first list brings the stored text back and says which change it is", async () => {
  const page = await open(fakeProcess({ own: { text: "stored", updated: 1 }, seq: 3 }));
  assert.equal(page.$("editor").value, "stored");
  assert.equal(page.js.saved, "stored");
  assert.equal(page.js.seen, 3);
  assert.equal(page.$("unsent").hidden, true);
});

test("a new BP opens on the Unsent list when there is a prompt to pick up", async () => {
  const page = await open(fakeProcess({ others: [row("old-11111111", "First prompt")] }));
  assert.equal(page.$("unsent").hidden, false);
  assert.equal(page.$("tab-unsent").hidden, false);
  assert.equal(page.$("unsent-count").textContent, "1");
  assert.equal(page.rows().length, 1);
});

test("every keystroke is saved, and each save says which change its text was built on", async () => {
  const proc = fakeProcess({ own: { text: "stored", updated: 1 }, seq: 3 });
  const page = await open(proc);
  await type(page, "stored!");
  await type(page, "stored!!");
  assert.deepEqual(proc.sent("/draft").map((body) => [body.text, body.base]), [["stored!", 3], ["stored!!", 4]]);
  assert.equal(typeof proc.sent("/draft")[0].tab, "string");
});

test("a text saved by another tab is followed, an older one is dropped", async () => {
  const proc = fakeProcess();
  const page = await open(proc);
  await type(page, "mine");                       // change 1, confirmed
  page.message({ own: "", seq: 0 });              // the stream's first message, late
  assert.equal(page.$("editor").value, "mine");
  page.message({ own: "from the other tab", seq: 2 });
  assert.equal(page.$("editor").value, "from the other tab");
  assert.equal(page.js.saved, "from the other tab");
  page.message({ own: "mine", seq: 1 });          // older than what this tab has
  assert.equal(page.$("editor").value, "from the other tab");
});

test("a tab with an unsaved change keeps its text and does not count the other one as seen", async () => {
  const proc = fakeProcess({ own: { text: "version 1", updated: 1 }, seq: 1 });
  const page = await open(proc);
  proc.down = true;
  await type(page, "version 1 and more");         // this save never arrives
  proc.down = false;
  page.message({ own: "version 2", seq: 2 });     // another tab saved meanwhile
  assert.equal(page.$("editor").value, "version 1 and more");
  await type(page, "version 1 and more!");
  // Built on change 1: the process sets "version 2" aside instead of losing it.
  assert.equal(proc.sent("/draft").pop().base, 1);
});

test("the rows a save reply brings are shown: the process set a newer text aside", async () => {
  const proc = fakeProcess();
  const page = await open(proc);
  const plain = proc.reply;
  proc.reply = (path, body) => {
    const reply = plain(path, body);
    if (path === "/draft") reply.body.others = [row("parked-00000", "version 2")];
    return reply;
  };
  await type(page, "version 1!");
  assert.equal(page.$("tab-unsent").hidden, false);
  assert.equal(page.$("unsent-count").textContent, "1");
  assert.equal(page.$("editor").value, "version 1!");
});

test("a save that could not reach the process is sent again as soon as the process answers", async () => {
  const proc = fakeProcess();
  const page = await open(proc);
  await type(page, "saved text");
  proc.down = true;
  await type(page, "saved text, plus a paragraph");
  assert.match(page.warning(), /process has exited/);
  assert.equal(page.js.kept(), false);
  proc.down = false;
  page.fireWindow("focus");                       // the user clicks back into the window
  await page.settle();
  assert.equal(proc.sent("/draft").pop().text, "saved text, plus a paragraph");
  assert.equal(page.js.saved, "saved text, plus a paragraph");
  assert.equal(page.warning(), "");
  assert.equal(page.js.kept(), true);
});

test("the first list is asked for again until it arrives", async () => {
  const proc = fakeProcess({ own: { text: "stored", updated: 1 }, seq: 1, down: true });
  const page = await open(proc);
  assert.equal(page.js.ready, false);
  assert.match(page.warning(), /Couldn't reach the Beautiful Prompter process/);
  proc.down = false;
  page.runTimers();
  await page.settle();
  assert.equal(page.js.ready, true);
  assert.equal(page.$("editor").value, "stored");
  assert.equal(page.warning(), "");
});

test("a park that failed is tried again when the process answers, and saving goes on", async () => {
  const proc = fakeProcess({ own: { text: "stored", updated: 1 }, seq: 1 });
  const release = proc.hold("/drafts");
  const page = await open(proc);
  await type(page, "typed early");
  proc.down = true;                               // the list arrives, then the process is away
  const plain = proc.fetch;
  proc.fetch = (url, init) => (url.startsWith("/drafts?") ? Promise.resolve(release()).then(() => {
    proc.calls.push({ path: "/drafts", body: undefined });
    return { status: 200, ok: true, json: async () => ({ ok: true, own: proc.own, others: [], seq: proc.seq }) };
  }) : plain(url, init));
  page.runTimers();                               // nothing to run; the first list is still held
  release();
  await page.settle();
  assert.equal(page.js.parking, true);
  assert.match(page.warning(), /Try again/);
  proc.fetch = plain;
  proc.down = false;
  page.stream().onopen();                         // the stream is back: the process answers
  await page.settle();
  assert.equal(page.js.parking, false);
  assert.deepEqual(proc.others.map((other) => other.text), ["stored"]);
  assert.equal(proc.own.text, "typed early");
  assert.equal(page.warning(), "");
});

test("getting the process back takes away only its own warning", async () => {
  const proc = fakeProcess();
  const page = await open(proc);
  proc.down = true;
  await type(page, "a");
  assert.match(page.warning(), /Couldn't reach|process has exited/);
  page.js.showError("another warning");           // something else is on the strip now
  proc.down = false;
  page.stream().onopen();
  await page.settle();
  assert.equal(page.warning(), "another warning");
});

test("send says when the process's file is another text than the one being sent", async () => {
  const early = fakeProcess({ own: { text: "stored, never sent", updated: 1 }, seq: 1 });
  early.hold("/drafts");
  const before = await open(early);
  await type(before, "typed early");
  before.$("send").click();
  await before.settle();
  assert.deepEqual(early.sent("/answer"), [{ text: "typed early", draft: false, k: "T" }]);

  const proc = fakeProcess();
  const page = await open(proc);
  await type(page, "the prompt");
  page.$("send").click();
  await page.settle();
  assert.deepEqual(proc.sent("/answer"), [{ text: "the prompt", k: "T" }]);
  assert.equal(page.$("idle").hidden, false);
});

test("kept() is true only for text the process has confirmed", async () => {
  const proc = fakeProcess();
  const page = await open(proc);
  assert.equal(page.js.kept(), false);            // nothing typed
  await type(page, "abc");
  assert.equal(page.js.kept(), true);
  const plain = proc.reply;
  proc.reply = (path, body) => (path === "/draft" ? { body: { ok: false, error: "io", reason: "disk full" } } : plain(path, body));
  await type(page, "abcd");
  assert.equal(page.js.kept(), false);
  assert.match(page.warning(), /Couldn't save this prompt \(disk full\)/);
  proc.reply = plain;
  await type(page, "abcde");
  assert.equal(page.js.kept(), true);
  assert.equal(page.warning(), "");
});

test("cancel lets the last save land before it tells the process", async () => {
  const proc = fakeProcess();
  const page = await open(proc);
  await type(page, "abc");
  page.type("abcd");                              // not confirmed yet
  page.$("cancel").click();
  await page.settle();
  assert.deepEqual(page.confirms, ["Cancel without sending?"]);
  const paths = proc.calls.map((call) => call.path);
  assert.ok(paths.lastIndexOf("/draft") < paths.indexOf("/cancel"));
  assert.equal(proc.own.text, "abcd");
  assert.equal(page.$("idle").hidden, false);
});

test("send and cancel wait while a row is loaded; a row is not loaded while sending", async () => {
  const proc = fakeProcess({ others: [row("old-11111111", "ROW ONE"), row("old-22222222", "ROW TWO")] });
  const page = await open(proc);
  page.js.showTab("write");
  await type(page, "mine");
  const releaseTake = proc.hold("/drafts/take");
  page.rows()[0].click();
  await page.settle();
  assert.equal(page.$("editor").readOnly, true);
  page.$("send").click();
  page.$("cancel").click();
  await page.settle();
  assert.deepEqual(proc.sent("/answer").concat(proc.sent("/cancel")), []);
  releaseTake();
  await page.settle();
  assert.equal(page.$("editor").value, "ROW ONE");
  assert.equal(page.$("editor").readOnly, false);
  assert.deepEqual(proc.others.map((other) => other.text).sort(), ["ROW TWO", "mine"]);

  const releaseAnswer = proc.hold("/answer");
  page.$("send").click();
  await page.settle();
  const takes = proc.sent("/drafts/take").length;
  page.rows()[0].click();
  await page.settle();
  assert.equal(proc.sent("/drafts/take").length, takes);
  releaseAnswer();
  await page.settle();
  assert.equal(page.$("idle").hidden, false);
});

test("a later list changes the rows and never the editor", async () => {
  const proc = fakeProcess({ own: { text: "mine", updated: 1 }, seq: 1 });
  const page = await open(proc);
  page.$("editor").value = "mine, not yet saved"; // no input event: nothing is sent
  proc.own = { text: "something else", updated: 2 };
  proc.others = [row("old-11111111", "A row")];
  page.fireWindow("focus");
  await page.settle();
  assert.equal(page.$("editor").value, "mine, not yet saved");
  assert.equal(page.js.saved, "mine");
  assert.equal(page.rows().length, 1);
  assert.equal(page.$("unsent").hidden, true);    // and the tab does not switch by itself
});

test("a run that cannot save says so and still sends", async () => {
  const proc = fakeProcess();
  const page = await open(proc, { config: { drafts: false, drafts_dir: "/nowhere" } });
  assert.match(page.warning(), /bp could not write to \/nowhere/);
  await type(page, "abc");
  assert.deepEqual(proc.calls, []);
  assert.equal(page.streams.length, 0);
  page.$("send").click();
  await page.settle();
  assert.deepEqual(proc.sent("/answer"), [{ text: "abc", k: "T" }]);
});
