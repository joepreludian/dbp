// The show page's own tools: the Preview and Raw tabs, Copy raw and Download.
// See harness.js for the stand-ins of the clipboard, Blob and the download link.
const { test } = require("node:test");
const assert = require("node:assert/strict");
const { loadPage, fakeProcess } = require("./harness.js");

const SHOW = {
  mode: "show", document: "# Doc\r\nline", file_name: "spec.md", file_path: "/p/spec.md",
  file_size: 12, is_markdown: true,
};

async function open(options = {}, config = {}) {
  const proc = fakeProcess();
  const page = loadPage(Object.assign({ fetch: proc.fetch, config: Object.assign({}, SHOW, config) }, options));
  await page.settle();
  page.proc = proc;
  return page;
}

test("opens on Preview; Raw holds the exact text and switching flips the panels", async () => {
  const page = await open();
  assert.equal(page.$("raw").hidden, true);
  assert.equal(page.$("doc-preview").hidden, false);
  assert.equal(page.$("tab-doc-preview").attributes["aria-selected"], "true");
  assert.equal(page.$("raw").value, SHOW.document);
  page.js.showDocTab("raw");
  assert.equal(page.$("raw").hidden, false);
  assert.equal(page.$("doc-preview").hidden, true);
  assert.equal(page.$("tab-doc-raw").attributes["aria-selected"], "true");
  assert.equal(page.$("tab-doc-preview").attributes["aria-selected"], "false");
  page.$("tab-doc-preview").click();
  assert.equal(page.$("raw").hidden, true);
  assert.equal(page.$("doc-preview").hidden, false);
});

test("the path line is fixed and the document holds no path", async () => {
  const page = await open();
  assert.equal(page.$("doc-path").textContent, "/p/spec.md (12 bytes)");
  assert.ok(!page.$("document").textContent.includes("/p/spec.md"));
});

test("a file that is not markdown shows Raw and no tabs", async () => {
  const page = await open({}, { is_markdown: false, file_name: "notes.txt" });
  assert.equal(page.$("tab-doc-preview").hidden, true);
  assert.equal(page.$("tab-doc-raw").hidden, true);
  assert.equal(page.$("raw").hidden, false);
  assert.equal(page.$("doc-preview").hidden, true);
  assert.equal(page.$("copy-raw").hidden, false);
  assert.equal(page.$("download").hidden, false);
});

test("Copy raw uses the clipboard and says Copied for 1.5 s", async () => {
  const page = await open();
  page.$("copy-raw").click();
  await page.settle();
  assert.deepEqual(page.clipboard, [SHOW.document]);
  assert.equal(page.$("copy-raw").textContent, "Copied");
  assert.ok(page.timers.some((timer) => timer.ms === 1500));
  page.runTimers();
  assert.equal(page.$("copy-raw").textContent, "Copy raw");
});

test("on plain http Copy raw falls back to execCommand", async () => {
  const commands = [];
  const page = await open({ secure: false, execCommand: (name) => { commands.push(name); return true; } });
  page.$("copy-raw").click();
  await page.settle();
  assert.deepEqual(commands, ["copy"]);
  assert.deepEqual(page.clipboard, []);
  assert.equal(page.$("copy-raw").textContent, "Copied");
});

test("a refused clipboard falls back to execCommand", async () => {
  const page = await open({
    clipboard: { writeText: () => Promise.reject(new Error("no")) },
    execCommand: () => true,
  });
  page.$("copy-raw").click();
  await page.settle();
  assert.equal(page.$("copy-raw").textContent, "Copied");
});

test("when every copy fails the text is selected on Raw and the message says so", async () => {
  const page = await open({ clipboard: undefined, execCommand: () => { throw new Error("blocked"); } });
  page.$("copy-raw").click();
  await page.settle();
  assert.equal(page.$("raw").hidden, false);
  assert.equal(page.$("raw").selected, true);
  assert.equal(page.warning(), "Couldn't copy. The text is selected: press Cmd/Ctrl+C.");
  assert.equal(page.$("copy-raw").textContent, "Copy raw");
});

test("Download saves the exact text under the file's name and releases the URL", async () => {
  const page = await open();
  page.$("download").click();
  page.runTimers();
  assert.deepEqual(page.blobs, [{ parts: [SHOW.document], type: "text/markdown;charset=utf-8" }]);
  assert.deepEqual(page.downloads, [{ href: "blob:1", download: "spec.md" }]);
  assert.deepEqual(page.revoked, ["blob:1"]);
});

test("a file that is not markdown downloads as plain text", async () => {
  const page = await open({}, { is_markdown: false, file_name: "notes.txt" });
  page.$("download").click();
  assert.equal(page.blobs[0].type, "text/plain;charset=utf-8");
  assert.equal(page.downloads[0].download, "notes.txt");
});

test("Copy and Download send nothing to the process", async () => {
  const page = await open();
  page.$("copy-raw").click();
  page.$("download").click();
  await page.settle();
  assert.deepEqual(page.proc.calls, []);
});

test("the answer box still needs text", async () => {
  const page = await open();
  assert.equal(page.$("send").disabled, true);
  page.$("answer").value = "  ";
  page.$("answer").fire("input");
  assert.equal(page.$("send").disabled, true);
  page.$("answer").value = "ok";
  page.$("answer").fire("input");
  assert.equal(page.$("send").disabled, false);
});
