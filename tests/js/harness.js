"use strict";
// A fake browser for src/bp/store.html: every store page runs in its own vm
// context, sharing one localStorage and one BroadcastChannel bus per world.
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const nodeCrypto = require("node:crypto");

const STORE_HTML = path.join(__dirname, "..", "..", "src", "bp", "store.html");
const PAGE_HTML = path.join(__dirname, "..", "..", "src", "bp", "page.html");
const CALL_TIMEOUT_MS = 300;
const SETTLE_MS = 100;
const TIME_SCALE = 10;

function storeScript() {
  const html = fs.readFileSync(STORE_HTML, "utf8");
  const plain = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)];
  if (!plain.length) throw new Error("store.html has no plain <script>");
  return plain[plain.length - 1][1];
}

function later(fn) {
  setImmediate(fn);
}

function createWorld(options = {}) {
  const hostname = options.hostname || "localhost";
  const frames = new Set();
  const channels = new Set();

  const world = {
    storage: new Map(),
    now: Date.now(),
    failWrites: null,
    open,
    kill(frame) {
      frame._detach();
    },
    settle() {
      return new Promise((resolve) => setTimeout(resolve, SETTLE_MS));
    },
  };

  function storageEvent(writer, key, newValue) {
    for (const other of frames) {
      if (other === writer) continue;
      later(() => {
        if (other.alive) other._dispatch("storage", { key, newValue });
      });
    }
  }

  function makeLocalStorage(frame) {
    const s = world.storage;
    return {
      get length() {
        return s.size;
      },
      key(i) {
        const keys = [...s.keys()];
        return i >= 0 && i < keys.length ? keys[i] : null;
      },
      getItem(k) {
        k = String(k);
        return s.has(k) ? s.get(k) : null;
      },
      setItem(k, v) {
        if (world.failWrites) {
          const err = new Error(world.failWrites);
          err.name = world.failWrites;
          throw err;
        }
        k = String(k);
        v = String(v);
        const old = s.has(k) ? s.get(k) : null;
        s.set(k, v);
        if (old !== v) storageEvent(frame, k, v);
      },
      removeItem(k) {
        k = String(k);
        if (!s.has(k)) return;
        s.delete(k);
        storageEvent(frame, k, null);
      },
      clear() {
        for (const k of [...s.keys()]) this.removeItem(k);
      },
    };
  }

  function makeBroadcastChannel(frame) {
    return class BroadcastChannel {
      constructor(name) {
        this.name = String(name);
        this.onmessage = null;
        this._listeners = [];
        this._frame = frame;
        this._closed = false;
        channels.add(this);
      }
      addEventListener(type, fn) {
        if (type === "message") this._listeners.push(fn);
      }
      removeEventListener(type, fn) {
        this._listeners = this._listeners.filter((f) => f !== fn);
      }
      postMessage(data) {
        if (this._closed || !this._frame.alive) return;
        for (const other of channels) {
          if (other === this || other.name !== this.name) continue;
          const copy = structuredClone(data);
          later(() => other._deliver(copy));
        }
      }
      close() {
        this._closed = true;
        channels.delete(this);
      }
      _deliver(data) {
        if (this._closed || !this._frame.alive) return;
        const event = { type: "message", data };
        if (typeof this.onmessage === "function") this.onmessage(event);
        for (const fn of [...this._listeners]) fn(event);
      }
    };
  }

  function open({ key, parentOrigin }) {
    const listeners = new Map();
    const timers = new Set();
    const waiting = new Map();
    const parent = {};
    const stranger = {};
    let seq = 0;
    let resolveReady;

    const frame = {
      key,
      parentOrigin,
      alive: true,
      pushes: [],
      targets: [],
      ready: new Promise((resolve) => {
        resolveReady = resolve;
      }),
      post(data, opts = {}) {
        if (!frame.alive) return;
        const event = {
          type: "message",
          data: structuredClone(data),
          origin: opts.origin === undefined ? parentOrigin : opts.origin,
          source: opts.fromParent === false ? stranger : parent,
        };
        later(() => {
          if (frame.alive) frame._dispatch("message", event);
        });
      },
      call(op, args = {}, opts = {}) {
        const n = ++seq;
        const data = { bp: "store", key: opts.key === undefined ? key : opts.key, seq: n, op, ...args };
        return new Promise((resolve, reject) => {
          const timer = setTimeout(() => {
            waiting.delete(n);
            reject(new Error(`no reply to ${op} (seq ${n})`));
          }, CALL_TIMEOUT_MS);
          waiting.set(n, (reply) => {
            clearTimeout(timer);
            waiting.delete(n);
            resolve(reply);
          });
          frame.post(data, opts);
        });
      },
      close() {
        if (!frame.alive) return;
        frame._dispatch("pagehide", { type: "pagehide", persisted: false });
        frame._detach();
      },
      _dispatch(type, event) {
        for (const fn of [...(listeners.get(type) || [])]) fn(event);
      },
      _detach() {
        frame.alive = false;
        frames.delete(frame);
        for (const t of timers) clearTimeout(t);
        timers.clear();
        for (const ch of [...channels]) if (ch._frame === frame) ch.close();
      },
    };

    parent.postMessage = (data, targetOrigin) => {
      if (!frame.alive) return;
      frame.targets.push(targetOrigin);
      if (targetOrigin !== "*" && targetOrigin !== parentOrigin) return;
      const msg = structuredClone(data);
      later(() => {
        if (!msg || msg.bp !== "store") return;
        if (msg.type === "ready") resolveReady(msg);
        else if (msg.type === "changed") frame.pushes.push(msg);
        else if (msg.type === "reply" && waiting.has(msg.seq)) waiting.get(msg.seq)(msg);
      });
    };

    const config = { textContent: JSON.stringify({ key, v: 1 }) };
    const sandbox = {
      parent,
      location: { hostname },
      document: {
        getElementById: (id) => (id === "bp-store-config" ? config : null),
      },
      localStorage: makeLocalStorage(frame),
      BroadcastChannel: makeBroadcastChannel(frame),
      setTimeout(fn, ms) {
        const t = setTimeout(() => {
          timers.delete(t);
          if (frame.alive) fn();
        }, (Number(ms) || 0) / TIME_SCALE);
        timers.add(t);
        return t;
      },
      clearTimeout(t) {
        timers.delete(t);
        clearTimeout(t);
      },
      Date: { now: () => world.now },
      crypto: {
        getRandomValues(arr) {
          nodeCrypto.randomFillSync(arr);
          return arr;
        },
      },
      URL,
      console,
      addEventListener(type, fn) {
        if (!listeners.has(type)) listeners.set(type, []);
        listeners.get(type).push(fn);
      },
      removeEventListener(type, fn) {
        if (listeners.has(type)) listeners.set(type, listeners.get(type).filter((f) => f !== fn));
      },
    };
    sandbox.window = sandbox;
    sandbox.self = sandbox;

    frames.add(frame);
    const context = vm.createContext(sandbox);
    vm.runInContext(storeScript(), context, { filename: "store.html" });
    return frame;
  }

  return world;
}

// The pure helpers of src/bp/page.html, from its <script id="bp-lib"> block.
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

module.exports = { createWorld, storeScript, loadPageLib };
