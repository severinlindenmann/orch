// What a click on a link does in a shared page folder (ORCH-4822). frame.js runs here with a small stand-in for the
// browser; the same clicks in a real one: e2e/walkthrough/publish-previews.mjs.
const test = require("node:test");
const assert = require("node:assert");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const SOURCE = fs.readFileSync(path.join(__dirname, "frame.js"), "utf8").replace("__PARENT_ORIGIN__", "");

const HOST = "https://publish.test";

// A frame that shows `entry` of a folder with these files. click(attrs) clicks a link and answers what happened.
// texts: what is in a file, when it matters; scripts: page -> its script tags, each {attrs, textContent}.
function frame(entry, names, base, { texts = {}, scripts = {} } = {}) {
  const on = { capture: [], bubble: [] };
  const seen = { pages: [], jumps: [], notes: [], blobs: [], revoked: [], head: [] };
  let message;
  const window = {
    parent: { postMessage() {} },
    fetch() {},
    addEventListener(type, fn, capture) {
      if (type === "message") message = fn;
      else if (type === "click") on[capture ? "capture" : "bubble"].push(fn);
    },
    removeEventListener() {},
  };
  const document = {
    baseURI: base || HOST + "/_/" + entry.slice(0, entry.lastIndexOf("/") + 1),
    readyState: "complete",
    open() { on.capture = []; on.bubble = []; },
    write(html) { seen.pages.push(html); },
    close() {},
    addEventListener() {},
    createElement: () => ({ setAttribute() {}, remove() {} }),
    documentElement: { appendChild(n) { seen.notes.push(n); } },
  };
  const location = { href: HOST + "/_/frame.html", hash: "", assign(u) { seen.jumps.push(u); this.href = u; this.hash = new URL(u).hash; } };
  class DOMParser {
    parseFromString(text) {
      const tags = (scripts[text.slice(1, -1)] || []).map(({ attrs, textContent }) => ({ textContent, attrs: { ...attrs }, getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; },
        setAttribute(k, v) { this.attrs[k] = v; }, removeAttribute(k) { delete this.attrs[k]; }, remove() {} }));
      seen.tags = tags;
      const which = (sel) => (sel.startsWith("script[src]") ? (n) => "src" in n.attrs : sel === "script:not([src])" ? (n) => !("src" in n.attrs)
        : sel.startsWith('script[type="importmap"') ? (n) => n.attrs.type === "importmap" : () => false);
      return { querySelectorAll: (sel) => tags.filter(which(sel)), querySelector: () => ({}), documentElement: { outerHTML: text },
        createElement: () => ({ attrs: {}, setAttribute(k, v) { this.attrs[k] = v; } }), head: { firstChild: null, insertBefore(n) { seen.head.unshift(n); return n; } } };
    }
  }
  const url = class extends URL { static createObjectURL(b) { seen.blobs.push(b); return "blob:null/" + seen.blobs.length; } static revokeObjectURL(u) { seen.revoked.push(u); } };
  vm.runInNewContext(SOURCE, { window, document, location, DOMParser, URL: url, Blob, TextDecoder, TextEncoder, Uint8Array,
    XMLHttpRequest: function () {}, setTimeout() {} });
  message({ source: window.parent, data: { entry, files: names.map((p) => ({ path: p, bytes: new TextEncoder().encode(texts[p] || "<" + p + ">") })) } });

  async function click(attrs, pageCode) {
    const a = {
      attrs: { ...attrs },
      matches: () => true,
      getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; },
      hasAttribute(k) { return k in this.attrs; },
      setAttribute(k, v) { this.attrs[k] = String(v); },
      removeAttribute(k) { delete this.attrs[k]; },
    };
    let stopped = false;
    const e = { defaultPrevented: false, preventDefault() { this.defaultPrevented = true; }, composedPath: () => [{}, a, document, window],
      stopPropagation() { stopped = true; }, stopImmediatePropagation() { stopped = true; } };
    on.capture.slice().forEach((f) => f(e));
    if (pageCode) pageCode(e, a);
    await null;
    await null;
    if (!stopped) on.bubble.slice().forEach((f) => f(e));
    return { followed: !e.defaultPrevented, attrs: a.attrs };
  }
  return { seen, click };
}
const FILES = ["site/index.html", "site/two.html", "site/docs/index.html", "site/book.pdf", "site/a.png", "top.txt"];

test("a PDF, a picture or another file of the folder downloads under its own name", async () => {
  const f = frame("site/index.html", FILES);
  for (const [href, name, type] of [["book.pdf", "book.pdf", "application/pdf"], ["./a.png?v=1", "a.png", "image/png"], ["../top.txt", "top.txt", "text/plain"]]) {
    const r = await f.click({ href, target: "_blank" });
    assert.ok(r.followed);
    assert.match(r.attrs.href, /^blob:/);
    assert.strictEqual(r.attrs.download, name);
    assert.ok(!("target" in r.attrs));
    assert.strictEqual(f.seen.blobs.at(-1).type, type);
  }
  assert.strictEqual(await f.seen.blobs[0].text(), "<site/book.pdf>");
  assert.strictEqual((await f.click({ href: "book.pdf", download: "Buch.pdf" })).attrs.download, "Buch.pdf");
  assert.strictEqual((await f.click({ href: "two.html", download: "" })).attrs.download, "two.html");
});

test("a jump link scrolls on the frame's own address, also in a subfolder and to another page", async () => {
  const f = frame("site/index.html", FILES);
  for (const [href, to] of [["#x", "#x"], ["#x", "#x"], ["index.html#y", "#y"], ["#", "#"], ["", "#"]]) {
    assert.ok(!(await f.click({ href })).followed);
    assert.strictEqual(f.seen.jumps.at(-1), HOST + "/_/frame.html" + to);
  }
  assert.strictEqual(f.seen.jumps.length, 5);
  assert.strictEqual(f.seen.pages.length, 1);
  await f.click({ href: "two.html#z" });
  assert.match(f.seen.pages.at(-1), /two\.html/);
  assert.strictEqual(f.seen.jumps.at(-1), HOST + "/_/frame.html#z");
});

test("a missing file says so in plain words and the page stays", async () => {
  const f = frame("site/index.html", FILES);
  assert.ok(!(await f.click({ href: "Preis%20liste.html" })).followed);
  assert.strictEqual(f.seen.notes[0].textContent, "“Preis liste.html” was not shared with this page. Ask the person who sent you the link for it.");
  assert.ok(!(await f.click({ href: "100%.pdf" })).followed);
  assert.match(f.seen.notes[1].textContent, /^“100%\.pdf”/);
  assert.strictEqual(f.seen.pages.length, 1);
});

test("pages open in place, a folder link is its index.html", async () => {
  const f = frame("site/index.html", FILES);
  for (const [href, page] of [["docs/", /docs\/index/], ["../two.html", /site\/two/], ["docs", /docs\/index/]]) {
    await f.click({ href });
    assert.match(f.seen.pages.at(-1), page);
  }
});

test("links to other sites open in a new tab; javascript:, blob: and data: links are left alone", async () => {
  const f = frame("site/index.html", FILES);
  for (const href of ["https://example.com/a.pdf", "//example.com", " mailto:a@example.com"]) {
    const r = await f.click({ href });
    assert.ok(r.followed);
    assert.strictEqual(r.attrs.target, "_blank");
    assert.strictEqual(r.attrs.rel, "noopener noreferrer");
  }
  for (const href of ["javascript:void 0", "blob:null/1", "data:text/plain,x"]) {
    assert.deepStrictEqual(await f.click({ href }), { followed: true, attrs: { href } });
  }
  const other = frame("index.html", ["index.html"], "https://example.com/docs/");
  assert.strictEqual((await other.click({ href: "book.pdf" })).attrs.target, "_blank");
});

test("the page's own click code goes first; code that only stops the click does not bring the grey page back", async () => {
  const f = frame("site/index.html", FILES);
  const shown = await f.click({ href: "a.png" }, (e, a) => { if (/\.png$/.test(a.getAttribute("href"))) e.preventDefault(); });
  assert.deepStrictEqual(shown, { followed: false, attrs: { href: "a.png" } }); // a page's own picture viewer
  assert.match((await f.click({ href: "a.png" }, (e) => e.stopPropagation())).attrs.href, /^blob:/);
  await f.click({ href: "#tab" }, (e) => e.preventDefault());
  await f.click({ href: "gone.html" }, (e) => { e.stopPropagation(); e.preventDefault(); });
  assert.deepStrictEqual([f.seen.jumps, f.seen.notes], [[], []]);
  assert.ok(!(await f.click({ href: "gone.html" }, (e) => e.stopPropagation())).followed);
  assert.ok(!(await f.click({ href: "#x" }, (e) => e.stopImmediatePropagation())).followed);
  assert.strictEqual(f.seen.notes.length, 1);
  assert.strictEqual(f.seen.jumps.length, 1);
});

// Imports between the scripts of a folder (ORCH-6611). In real browsers: e2e/walkthrough/publish-imports.mjs.
const { findImports } = require("./frame.js");
// the script with <name> around each import found and {...} around what stands in import(...)
function marked(text) {
  let out = "";
  let at = 0;
  for (const i of findImports(text)) {
    out += text.slice(at, i.from) + (i.call ? { start: "{", end: "}" }[i.call] : "<" + text.slice(i.from + 1, i.to - 1) + ">");
    at = i.to;
  }
  return out + text.slice(at);
}

test("every way to write an import is found", () => {
  for (const [text, want] of [
    ['import "./a.js";', "import <./a.js>;"],
    ["import a,{b as c}from'./a.js'", "import a,{b as c}from<./a.js>"],
    ['import * as a from "./a.js"', "import * as a from <./a.js>"],
    ['import {\n  a, // from "./no.js"\n  b,\n} /* x */ from /* y */ "./a.js"', 'import {\n  a, // from "./no.js"\n  b,\n} /* x */ from /* y */ <./a.js>'],
    ['export * from "./a.js";export{b}from"./b.js"', "export * from <./a.js>;export{b}from<./b.js>"],
    ['import d from "./d.json" with { type: "json" }', 'import d from <./d.json> with { type: "json" }'],
    ['import from from "./a.js"', "import from from <./a.js>"],
    ['x(await import("./a.js"))', 'x(await import({"./a.js"}))'],
    ['import(`./${n ? "a" : "b"}.js`, { with: f(1, 2) })', 'import({`./${n ? "a" : "b"}.js`}, { with: f(1, 2) })'],
    ['import("./" + (await import("./n.js")).n)', 'import({"./" + (await import({"./n.js"})).n})'],
    ['`${import("./a.js")}`', '`${import({"./a.js"})}`'],
    ['[...import("./a.js")]', '[...import({"./a.js"})]'],
    ['a = b / 2; import "./a.js"; c = d / 2', "a = b / 2; import <./a.js>; c = d / 2"],
    ['a++ / 2; import("./a.js") / 2', 'a++ / 2; import({"./a.js"}) / 2'],
    ['if (x) /"/.test(y); import "./a.js"', 'if (x) /"/.test(y); import <./a.js>'],
    ['f = {}/2; s = x => { return /[/"]/ }\n/\'/.test(s); import "./a.js"', 'f = {}/2; s = x => { return /[/"]/ }\n/\'/.test(s); import <./a.js>'],
    ['#!/usr/bin/env node "\nimport "./a.js"', '#!/usr/bin/env node "\nimport <./a.js>'],
  ]) assert.strictEqual(marked(text), want);
});

test("the same words elsewhere are left alone", () => {
  for (const text of [
    `s = 'import "./a.js"'; t = "from './a.js'"`, '// import "./a.js"\n/* import("./a.js") */', '`import "./a.js" ${x} from "./a.js"`',
    '/import("a")from "b"/.test(x)', 'x.import("./a.js"); x?.import("./a.js"); this.#import("./a.js")', '({ import(a) { return a }, from: "./a.js" })',
    "import.meta.url", 'x = { "from": "./a.js" }; from("./a.js")', '/* import "./a.js"', "'import", "`import ${", "import(", ")}]import",
  ]) assert.strictEqual(marked(text), text);
});

test("a script made to be slow to read is read in one go", () => {
  const start = Date.now();
  for (const piece of ["/[", "/[ ", "a/", "`${", "import(", "({[", "'\\", "/*", "from\"", "import(a,", "}"]) findImports("import " + piece.repeat(100000));
  // Read more than once per character, this takes many minutes; the limit is wide so a busy machine does not fail it.
  assert.ok(Date.now() - start < 60000, "took " + (Date.now() - start) + " ms");
});

test("a script file that imports a file of the folder gets its name, and the page the list of names", async () => {
  const texts = { "js/app.js": 'import { a } from "./lib/a.js"; import "./gone.js"; import "https://example.com/x.js"; import "lib/a.js"; import("../two.js")',
    "js/lib/a.js": 'export * from "../../two.js"', "two.js": 'import "./js/app.js"' };
  const page = [{ attrs: { type: "importmap" }, textContent: '{"imports":{"k/":"./js/lib/","far":"https://example.com/y.js"}}' }, { attrs: { type: "module", src: "js/app.js", integrity: "sha384-x" } },
    { attrs: { type: "module" }, textContent: 'import "/two.js"' }, { attrs: { type: "application/json" }, textContent: 'import "/two.js"' }];
  const f = frame("index.html", ["index.html", "b.html", "a.png", ...Object.keys(texts)], undefined, { texts, scripts: { "index.html": page, "b.html": page } });
  const look = async (n) => {
    const [map, app, inline, json] = f.seen.tags;
    const { imports } = JSON.parse(map.textContent);
    const text = (u) => f.seen.blobs[u.split("/").pop() - 1].text();
    assert.strictEqual(await text(app.attrs.src), `import { a } from "orch:/${n}/js/lib/a.js"; import "./gone.js"; import "https://example.com/x.js"; import "lib/a.js"; import((globalThis.__orchImport||((b,r)=>r))("js/app.js","../two.js"))`);
    assert.strictEqual(await text(imports[`orch:/${n}/js/lib/a.js`]), `export * from "orch:/${n}/two.js"`);
    assert.strictEqual(await text(imports[`orch:/${n}/two.js`]), `import "orch:/${n}/js/app.js"`);
    assert.strictEqual(imports[`orch:/${n}/js/app.js`], app.attrs.src);
    assert.ok(!("integrity" in app.attrs));
    assert.deepStrictEqual(Object.keys(imports).sort(), ["far", "k/a.js", `orch:/${n}/js/app.js`, `orch:/${n}/js/lib/a.js`, `orch:/${n}/two.js`]);
    assert.strictEqual(imports["k/a.js"], imports[`orch:/${n}/js/lib/a.js`]);
    assert.strictEqual(imports.far, "https://example.com/y.js");
    assert.strictEqual(inline.textContent, `import "orch:/${n}/two.js"`);
    assert.strictEqual(json.textContent, 'import "/two.js"');
  };
  await look(1);
  const before = f.seen.blobs.length;
  await f.click({ href: "b.html" }); // new addresses, the old ones are given back: memory does not grow
  await look(2);
  assert.strictEqual(f.seen.revoked.length, 3);
  assert.strictEqual(f.seen.blobs.length, before + 3);
});

test("a page without imports is written as before", () => {
  const f = frame("index.html", ["index.html", "a.js"], undefined, { texts: { "a.js": "let important = 1" }, scripts: { "index.html": [{ attrs: { type: "module", src: "a.js" } }] } });
  assert.strictEqual(f.seen.head.length, 0);
  assert.strictEqual(f.seen.blobs.length, 1);
});
