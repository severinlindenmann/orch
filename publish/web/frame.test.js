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
function frame(entry, names, base) {
  const on = { capture: [], bubble: [] };
  const seen = { pages: [], jumps: [], notes: [], blobs: [] };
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
      const none = { querySelectorAll: () => [], querySelector: () => ({}) };
      return { ...none, documentElement: { outerHTML: text } };
    }
  }
  const url = class extends URL { static createObjectURL(b) { seen.blobs.push(b); return "blob:null/" + seen.blobs.length; } };
  vm.runInNewContext(SOURCE, { window, document, location, DOMParser, URL: url, Blob, TextDecoder, TextEncoder, Uint8Array,
    XMLHttpRequest: function () {}, setTimeout() {} });
  message({ source: window.parent, data: { entry, files: names.map((p) => ({ path: p, bytes: new TextEncoder().encode("<" + p + ">") })) } });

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
