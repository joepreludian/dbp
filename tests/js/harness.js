"use strict";
// Loads the pure helpers of src/bp/page.html (the <script id="bp-lib"> block)
// into their own vm context, so they can be tested without a browser.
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

module.exports = { loadPageLib };
