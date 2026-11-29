"use strict";
// Runs the scripts of src/bp/page.html without a browser, each time in a fresh
// vm context: loadPageLib() gives the pure helpers of the <script id="bp-lib">
// block, loadPage() the whole write or show page on a fake document, with a
// fake fetch, a fake EventSource and timers that run only when a test says so.
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const PAGE_HTML = path.join(__dirname, "..", "..", "src", "bp", "page.html");

function loadPageLib() {
  const html = fs.readFileSync(PAGE_HTML, "utf8");
  const match = html.match(/<script id="bp-lib">([\s\S]*?)<\/script>/);
  if (!match) throw new Error('page.html has no <script id="bp-lib">');
  const context = vm.createContext({});
  vm.runInContext(match[1], context, { filename: "page.html#bp-lib" });
  const lib = {};
  for (const name of ["sizeLabel", "whenLabel", "originLabel", "originTitle", "makeSaver", "mirrorText", "firstStep"]) {
    if (typeof context[name] !== "function") throw new Error(`bp-lib has no function ${name}`);
    lib[name] = context[name];
  }
  return lib;
}

// A stand-in for one DOM element: just what the page's script touches.
function makeElement(document, tag, id) {
  const handlers = {};
  let text = "";
  const node = {
    tagName: String(tag).toUpperCase(),
    id: id || "",
    children: [],
    hidden: false,
    disabled: false,
    readOnly: false,
    value: "",
    className: "",
    title: "",
    type: "",
    innerHTML: "",
    dataset: {},
    attributes: {},
    selectionStart: 0,
    selectionEnd: 0,
    get textContent() {
      return text + node.children.map((child) => child.textContent).join("");
    },
    set textContent(value) {
      text = String(value);
      node.children = [];
    },
    get firstChild() {
      return node.children[0] || null;
    },
    addEventListener(type, fn) {
      (handlers[type] = handlers[type] || []).push(fn);
    },
    fire(type, event) {
      for (const fn of handlers[type] || []) fn(event || { preventDefault() {} });
    },
    appendChild(child) {
      node.children.push(child);
      return child;
    },
    insertBefore(child) {
      node.children.unshift(child);
      return child;
    },
    replaceChildren(...kids) {
      node.children = kids;
    },
    setAttribute(name, value) {
      node.attributes[name] = String(value);
    },
    getAttribute(name) {
      return name in node.attributes ? node.attributes[name] : null;
    },
    querySelectorAll(tagName) {
      const found = [];
      (function walk(parent) {
        for (const child of parent.children || []) {
          if (child.tagName === tagName.toUpperCase()) found.push(child);
          walk(child);
        }
      })(node);
      return found;
    },
    focus() {
      document.activeElement = node;
    },
    click() {
      if (!node.disabled) node.fire("click");
    },
    select() {
      node.selected = true;
    },
  };
  return node;
}

// The page as a browser tab would run it. options: config (merged over a write
// run that saves), fetch(url, init) (required), confirm (default: yes),
// clipboard (an object with writeText; default a recorder, undefined for none),
// secure (window.isSecureContext, default true), execCommand (default: fails).
function loadPage(options = {}) {
  const html = fs.readFileSync(PAGE_HTML, "utf8");
  const lib = html.match(/<script id="bp-lib">([\s\S]*?)<\/script>/)[1];
  const main = html.slice(html.lastIndexOf("<script>") + "<script>".length, html.lastIndexOf("</script>"));
  const config = Object.assign({
    mode: "write", token: "T", title: null, version: "0",
    context: { folder: "f", path: "/f", repo: null, branch: null, host: "box" },
    drafts: true, drafts_dir: "/s/drafts",
  }, options.config);

  const elements = new Map();
  const windowHandlers = {};
  const documentHandlers = {};
  const document = {
    activeElement: null,
    title: "",
    cookie: "",
    documentElement: { classList: { toggle: () => false } },
    getElementById: (id) => elements.get(id) || null,
    createElement: (tag) => makeElement(document, tag),
    createElementNS: (ns, tag) => makeElement(document, tag),
    createTextNode: (text) => ({ tagName: "#text", children: [], textContent: String(text) }),
    addEventListener(type, fn) {
      (documentHandlers[type] = documentHandlers[type] || []).push(fn);
    },
  };
  // Every element with an id exists, hidden when the markup says so.
  for (const match of html.matchAll(/<([a-zA-Z]+)[^>]*\bid="([^"]+)"[^>]*>/g)) {
    const node = makeElement(document, match[1], match[2]);
    node.hidden = /\shidden[\s>=]/.test(match[0]);
    elements.set(match[2], node);
  }
  elements.get("bp-config").textContent = JSON.stringify(config);

  const page = {
    streams: [], timers: [], confirms: [], answer: options.confirm !== false,
    clipboard: [], blobs: [], downloads: [], revoked: [],
  };
  const clipboard = "clipboard" in options ? options.clipboard : {
    writeText(text) {
      page.clipboard.push(text);
      return Promise.resolve();
    },
  };
  document.execCommand = options.execCommand || (() => false);
  document.body = makeElement(document, "body");
  document.body.removeChild = (child) => {
    document.body.children = document.body.children.filter((kid) => kid !== child);
  };
  // A download link records what it would save when it is clicked.
  document.createElement = (tag) => {
    const node = makeElement(document, tag);
    if (node.tagName === "A") {
      node.click = () => page.downloads.push({ href: node.href, download: node.download });
    }
    return node;
  };
  class Blob {
    constructor(parts, init) {
      page.blobs.push({ parts: Array.from(parts), type: init && init.type });
    }
  }

  class EventSource {
    constructor(url) {
      this.url = url;
      this.readyState = 0;
      page.streams.push(this);
    }
    close() {
      this.readyState = 2;
    }
  }

  const sandbox = {
    document,
    EventSource,
    Blob,
    navigator: clipboard === undefined ? {} : { clipboard },
    isSecureContext: options.secure !== false,
    URL: {
      createObjectURL: () => "blob:" + page.blobs.length,
      revokeObjectURL: (url) => page.revoked.push(url),
    },
    marked: { parse: (text) => text },
    fetch: (url, init) => options.fetch(url, init),
    confirm(question) {
      page.confirms.push(question);
      return page.answer;
    },
    setTimeout(fn, ms) {
      page.timers.push({ fn, ms });
      return page.timers.length;
    },
    clearTimeout() {},
    addEventListener(type, fn) {
      (windowHandlers[type] = windowHandlers[type] || []).push(fn);
    },
  };
  sandbox.window = sandbox;
  const context = vm.createContext(sandbox);
  vm.runInContext(lib, context, { filename: "page.html#bp-lib" });
  vm.runInContext(main, context, { filename: "page.html#main" });

  return Object.assign(page, {
    js: context, // the script's own variables and functions: js.saved, js.kept()
    $: (id) => elements.get(id),
    // Replaces the editor's text as typing would.
    type(text) {
      elements.get("editor").value = text;
      elements.get("editor").fire("input");
    },
    fireWindow(type, event) {
      for (const fn of windowHandlers[type] || []) fn(event || {});
    },
    // The newest event stream the page opened.
    stream() {
      return page.streams[page.streams.length - 1];
    },
    // What the process pushes down the stream.
    message(data) {
      page.stream().onmessage({ data: JSON.stringify(data) });
    },
    // Runs the timers set so far, as if their time had come.
    runTimers() {
      for (const timer of page.timers.splice(0)) timer.fn();
    },
    // Lets every promise chain that can move finish.
    async settle() {
      for (let i = 0; i < 20; i++) await new Promise((resolve) => setImmediate(resolve));
    },
    rows() {
      return elements.get("unsent-list").children.map((li) => li.querySelectorAll("button")[0]);
    },
    warning() {
      return elements.get("error").hidden ? "" : elements.get("error").textContent;
    },
  });
}

// A stand-in for the bp process behind a page: it answers the page's requests
// from a small state and records every call. Tests change the state, take the
// process away (down), hold one path's replies back (hold) or replace reply().
function fakeProcess(state = {}) {
  const gates = {};
  const proc = Object.assign({ own: null, others: [], seq: 0, down: false, calls: [] }, state);

  proc.fetch = (url, init = {}) => {
    const path = url.split("?")[0];
    const body = init.body ? JSON.parse(init.body) : undefined;
    proc.calls.push({ path, body });
    if (proc.down) return Promise.reject(new TypeError("Failed to fetch"));
    const answer = () => {
      const reply = proc.reply(path, body);
      const status = reply.status || 200;
      return { status, ok: status === 200, json: async () => reply.body };
    };
    return gates[path] ? gates[path].promise.then(answer) : Promise.resolve().then(answer);
  };

  proc.reply = (path, body) => {
    if (path === "/drafts") return { body: { ok: true, own: proc.own, others: proc.others, seq: proc.seq } };
    if (path === "/draft") {
      proc.seq += 1;
      proc.own = body.text.trim() ? { text: body.text, updated: 1 } : null;
      return { body: { ok: true, seq: proc.seq } };
    }
    if (path === "/drafts/take") {
      const taken = proc.others.find((other) => other.id === body.from);
      if (!taken) return { body: { ok: false, error: "gone", others: proc.others } };
      proc.others = proc.others.filter((other) => other !== taken);
      if (proc.own) proc.others = [row("parked-" + proc.seq, proc.own.text)].concat(proc.others);
      proc.seq += 1;
      proc.own = { text: taken.text, updated: taken.updated };
      return { body: { ok: true, own: proc.own, others: proc.others, seq: proc.seq } };
    }
    if (path === "/drafts/park") {
      const parked = proc.own ? "parked-00000" : null;
      if (proc.own) proc.others = [row(parked, proc.own.text)].concat(proc.others);
      proc.own = null;
      return { body: { ok: true, parked, others: proc.others } };
    }
    if (path === "/drafts/remove") {
      proc.others = proc.others.filter((other) => !body.ids.includes(other.id));
      return { body: { ok: true, removed: body.ids, others: proc.others } };
    }
    return { body: { ok: true } }; // /answer and /cancel
  };

  // Replies to `path` wait until release() is called.
  proc.hold = (path) => {
    let release;
    gates[path] = { promise: new Promise((resolve) => { release = resolve; }) };
    return () => {
      delete gates[path];
      release();
    };
  };

  proc.sent = (path) => proc.calls.filter((call) => call.path === path).map((call) => call.body);
  return proc;
}

// One row of the Unsent list, as the process summarises another prompt.
function row(id, text, held = false) {
  return { id, text, title: text.split("\n")[0], size: text.length, updated: 1795970536000, origin: { host: "box" }, held };
}

module.exports = { loadPageLib, loadPage, fakeProcess, row };
