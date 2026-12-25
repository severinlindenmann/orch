// ORCH-5321: the piece reader (pieces.js) and the service worker (worker.js), without a browser.
const test = require("node:test");
const assert = require("node:assert");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const crypto = require("node:crypto");
const O = require("./pieces.js");
const P = require("./file.js");
const W = require("./worker.js");

const v = JSON.parse(fs.readFileSync(path.join(__dirname, "../../contracts/vectors/publish-blob-v2.json"), "utf8"));
const hex = (h) => Uint8Array.from(Buffer.from(h, "hex"));
const key = (k) => P.b64urlToBytes(k);
const sha = (b) => crypto.createHash("sha256").update(b).digest("hex");

// an independent writer (node's own AES-GCM), so the reader is not checked against itself
function seal(content, name, type, linkKey, inner, wrapIv) {
  const gcm = (k, iv, aad, data) => {
    const c = crypto.createCipheriv("aes-256-gcm", k, iv).setAAD(aad);
    return Buffer.concat([c.update(data), c.final(), c.getAuthTag()]);
  };
  const iv = (n) => { const b = Buffer.alloc(12); b.writeUInt32BE(n, 8); return b; };
  const head = Buffer.from(JSON.stringify({ name, type, size: content.length }));
  const h = Buffer.alloc(4);
  h.writeUInt32BE(head.length + 16);
  const front = Buffer.concat([Buffer.from("OPF2"), wrapIv, gcm(linkKey, wrapIv, Buffer.from("OPF2"), inner), h]);
  const start = Buffer.concat([front, gcm(inner, iv(0), front, head)]);
  const bind = crypto.createHash("sha256").update(start).digest();
  const out = [start];
  for (let i = 0; i * O.PIECE < content.length; i++) out.push(gcm(inner, iv(i + 1), bind, content.subarray(i * O.PIECE, (i + 1) * O.PIECE)));
  return new Uint8Array(Buffer.concat(out));
}
const N = v.three_pieces.size;
const big = new Uint8Array(N).map((_, i) => (7 * i + (i >> 8)) & 255);
const LINK = Buffer.from(key(v.three_pieces.key_b64url));
const blob = seal(big, "three.bin", "application/octet-stream", LINK, Buffer.from(v.inner_key_hex, "hex"), Buffer.from(v.wrap_iv_hex, "hex"));

// a server with ranges; breaks: how many answers end after 300 KB
function server(data, breaks = 0) {
  const asked = [];
  const ask = async (from, to) => {
    asked.push([from, to]);
    let part = data.slice(from, to + 1);
    if (breaks-- > 0) part = part.slice(0, 300000);
    const steps = [];
    for (let i = 0; i < part.length; i += 100001) steps.push(part.slice(i, i + 100001)); // never on a piece's edge
    return new Response(new ReadableStream({ pull(c) { steps.length ? c.enqueue(steps.shift()) : c.close(); } }, { highWaterMark: 0 }),
      { status: 206, headers: { "content-range": `bytes ${from}-${Math.min(to, data.length - 1)}/${data.length}` } });
  };
  return { ask, asked };
}
async function read(r) {
  const out = [];
  for (let b = await r.next(); b; b = await r.next()) out.push(Buffer.from(b));
  return Buffer.concat(out);
}

test("the vectors: good ones open, every bad one is refused", async () => {
  for (const n of ["good", "good_with_note", "good_empty"]) {
    const r = await O.openAll(hex(v[n].blob_hex), key(v[n].key_b64url));
    assert.equal(JSON.stringify(r.header), v[n].header_json);
    assert.equal(Buffer.from(r.content).toString("utf8"), v[n].content_utf8);
  }
  assert.equal(blob.length, v.three_pieces.blob_len);
  assert.equal(sha(blob), v.three_pieces.blob_sha256);
  assert.equal(sha((await O.openAll(blob, LINK)).content), v.three_pieces.content_sha256);
  for (const c of v.must_fail) await assert.rejects(O.openAll(hex(c.blob_hex), key(c.key_b64url)), { message: O.FAIL }, c.name);
});

test("any part of the file, over the edges, with only the pieces it needs", async () => {
  const { file } = await O.open(blob.slice(0, O.FIRST), blob.length, LINK);
  for (const [a, b] of [[0, 0], [0, 1], [O.PIECE - 1, O.PIECE], [O.PIECE, 2 * O.PIECE - 1], [N - 1, N - 1], [5, N - 1], [0, N - 1]]) {
    const s = server(blob);
    assert.ok((await read(O.reader(file, s.ask, a, b))).equals(Buffer.from(big.subarray(a, b + 1))), `${a}-${b}`);
    assert.equal(s.asked.length, 1);
    const piece = O.PIECE + O.TAG;
    assert.equal(s.asked[0][0], file.at + Math.floor(a / O.PIECE) * piece);
    assert.equal(s.asked[0][1], Math.min(file.at + (Math.floor(b / O.PIECE) + 1) * piece, blob.length) - 1);
  }
});

test("a broken line goes on from the piece it stopped at, and gives up in the end", async () => {
  const { file } = await O.open(blob.slice(0, O.FIRST), blob.length, LINK);
  const s = server(blob, 2);
  assert.equal(sha(await read(O.reader(file, s.ask, 0, N - 1, { waits: [1, 1, 1] }))), v.three_pieces.content_sha256);
  assert.equal(s.asked.length, 3);
  await assert.rejects(read(O.reader(file, server(blob, 99).ask, 0, N - 1, { waits: [1, 1] })), /line broke/);
});

test("a file replaced while it is open is noticed, never mixed", async () => {
  const { file } = await O.open(blob.slice(0, O.FIRST), blob.length, LINK);
  const other = seal(big, "three.bin", "application/octet-stream", LINK, crypto.randomBytes(32), crypto.randomBytes(12));
  assert.equal(other.length, blob.length);
  await assert.rejects(read(O.reader(file, server(other).ask, 0, N - 1)), { message: O.CHANGED });
  await assert.rejects(read(O.reader(file, server(other.slice(0, -1)).ask, 0, N - 1)), { message: O.CHANGED });
  await assert.rejects(read(O.reader(file, async () => new Response("", { status: 410 }), 0, N - 1)), { message: O.CHANGED });
});

test("nothing is read ahead: a player that stops asking stops the download", async () => {
  const { file } = await O.open(blob.slice(0, O.FIRST), blob.length, LINK);
  let given = 0;
  let aborted = false;
  const r = O.reader(file, async (from, to, signal) => {
    signal.addEventListener("abort", () => { aborted = true; });
    let at = from;
    return new Response(new ReadableStream({ pull(c) { const b = blob.slice(at, Math.min(at + 65536, to + 1)); at += b.length; given += b.length; b.length ? c.enqueue(b) : c.close(); } }, { highWaterMark: 0 }),
      { status: 206, headers: { "content-range": `bytes ${from}-${to}/${blob.length}` } });
  }, 0, N - 1);
  await r.next();
  assert.ok(given < O.PIECE + 3 * 65536, String(given));
  r.stop();
  assert.ok(aborted);
  assert.equal(await r.next(), null);
});

test("collect gives every byte in order and says how far it is", async () => {
  const { file } = await O.open(blob.slice(0, O.FIRST), blob.length, LINK);
  const out = new Uint8Array(N);
  const said = [];
  const s = server(blob);
  await P.collect({ file, size: N, start: blob.slice(0, O.FIRST) }, s.ask, (b, at) => out.set(b, at), (got, all) => said.push([got, all]));
  assert.equal(sha(out), v.three_pieces.content_sha256);
  assert.deepEqual(said, [[O.PIECE, N], [2 * O.PIECE, N], [N, N]]);
  assert.equal(s.asked[0][0], file.at + O.PIECE + O.TAG); // the first piece came with the header
});

test("which browsers and kinds go which way", () => {
  assert.deepEqual(["video", "audio", "csv", "code", "image", "pdf", "bundle", ""].map(P.needs), ["stream", "stream", "text", "text", "all", "all", "all", "none"]);
  assert.ok(P.isPhone({ userAgent: "… iPhone …", maxTouchPoints: 5 }));
  assert.ok(P.isPhone({ userAgent: "Macintosh; Intel Mac OS X", maxTouchPoints: 5 })); // an iPad
  assert.ok(!P.isPhone({ userAgent: "Macintosh; Intel Mac OS X", maxTouchPoints: 0 }));
  assert.ok(P.isSafari({ vendor: "Apple Computer, Inc." }));
  assert.ok(!P.isSafari({ vendor: "Google Inc." }));
});

test("worker: byte ranges", () => {
  assert.deepEqual(W.rangeOf("bytes=0-1", 10), [0, 1]);
  assert.deepEqual(W.rangeOf("bytes=4-", 10), [4, 9]);
  assert.deepEqual(W.rangeOf("bytes=4-99", 10), [4, 9]);
  assert.deepEqual(W.rangeOf("bytes=-3", 10), [7, 9]);
  assert.equal(W.rangeOf("bytes=10-", 10), false);
  assert.equal(W.rangeOf("bytes=0-", 0), null);
  for (const h of [null, "", "bytes=-", "bytes=5-4", "bytes=0-1,3-4", "items=0-1"]) assert.equal(W.rangeOf(h, 10), null);
});

test("worker: the saved name never breaks out of its header", () => {
  assert.equal(W.savedAs("Büro \"x\"\r\nX: y/../z.mp4"), "attachment; filename=\"B_ro _x___X_ y_.._z.mp4\"; filename*=UTF-8''B%C3%BCro%20%22x%22__X%3A%20y_.._z.mp4");
  assert.doesNotThrow(() => new Headers({ "content-disposition": W.savedAs("\ud800 🎬 \udc00") }));
  assert.match(W.savedAs("🎬.mp4"), /%F0%9F%8E%AC\.mp4$/);
});

// The worker in a sandbox with the few browser parts it uses.
function runWorker(ask) {
  const on = {};
  class Scope {}
  const clients = [];
  const g = Object.assign(new Scope(), {
    ServiceWorkerGlobalScope: Scope, URL, Response, ReadableStream, Uint8Array, DataView, TextDecoder, AbortController, MessageChannel, Map, Promise, setTimeout, clearTimeout, crypto: globalThis.crypto,
    location: new URL("https://p.example/f/worker.js"),
    addEventListener: (n, f) => { on[n] = f; },
    fetch: (u, o) => { const m = /^bytes=(\d+)-(\d+)$/.exec(o.headers.Range); assert.equal(u, "/f/f_abc/blob"); return ask(+m[1], +m[2], o.signal); },
    clients: { get: async (id) => clients.find((c) => c.id === id) || null, matchAll: async () => clients },
  });
  g.self = g;
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, "pieces.js"), "utf8") + "\n" + fs.readFileSync(path.join(__dirname, "worker.js"), "utf8"), g);
  const get = (url, headers = {}, clientId = "", method = "GET") => {
    let r = null;
    on.fetch({ request: { url: "https://p.example" + url, method, headers: new Headers(headers) }, clientId, respondWith: (x) => { r = x; } });
    return r;
  };
  return { on, clients, get };
}
const CODE = "A".repeat(22);
const page = (id, url, open, said = []) => ({ id, url, said, postMessage(m, ports) { said.push(m); if (m.need && ports) ports[0].postMessage(open || null); } });

test("worker: answers the player and the download, asks the page again after a stop, and nobody else", async () => {
  const { file } = await O.open(blob.slice(0, O.FIRST), blob.length, LINK);
  const w = runWorker(server(blob).ask);
  const open = { code: CODE, id: "f_abc", type: "video/mp4", name: "a.mp4", file };
  // every other address of the site is left alone
  for (const u of ["/f/f_abc", "/f/f_abc/blob", "/f/f_abc/open/short/play", `/f/f_abc/open/${CODE}/other`]) assert.equal(w.get(u), null);
  assert.equal(w.get(`/f/f_abc/open/${CODE}/play`, {}, "", "POST"), null);
  // the worker was stopped (it knows nothing): it asks the page that wants to play
  const said = [];
  w.clients.push(page("p1", "https://p.example/f/f_abc", open, said));
  const r = await w.get(`/f/f_abc/open/${CODE}/play`, { range: `bytes=${O.PIECE - 2}-` }, "p1");
  assert.equal(r.status, 206);
  assert.equal(r.headers.get("content-range"), `bytes ${O.PIECE - 2}-${N - 1}/${N}`);
  assert.equal(r.headers.get("content-type"), "video/mp4");
  assert.match(r.headers.get("content-security-policy"), /sandbox/);
  assert.ok(Buffer.from(await r.arrayBuffer()).equals(Buffer.from(big.subarray(O.PIECE - 2))));
  assert.deepEqual(said.map((m) => m.need), [CODE]);
  // the download: the whole file under its name, and the page hears how far it is
  const s = await w.get(`/f/f_abc/open/${CODE}/save`);
  assert.equal(s.status, 200);
  assert.equal(s.headers.get("content-type"), "application/octet-stream");
  assert.match(s.headers.get("content-disposition"), /^attachment; filename="a\.mp4"/);
  assert.equal(sha(Buffer.from(await s.arrayBuffer())), v.three_pieces.content_sha256);
  await new Promise((ok) => setTimeout(ok, 5));
  assert.deepEqual(said.filter((m) => m.sent).map((m) => m.sent), [O.PIECE, 2 * O.PIECE, N]);
  assert.ok(said.some((m) => m.done));
  // the code belongs to this file only
  assert.equal((await w.get(`/f/f_other/open/${CODE}/play`)).status, 404);
  assert.equal((await w.get(`/f/f_abc/open/${CODE}/play`, { range: `bytes=${N}-` })).status, 416);
});

test("reader: a silent line is cut and dialled again; a server error is no replaced file", async () => {
  const { file } = await O.open(blob.slice(0, O.FIRST), blob.length, LINK);
  const s = server(blob);
  const first = [
    async () => new Response(new ReadableStream({}), { status: 206, headers: { "content-range": `bytes ${file.at}-${blob.length - 1}/${blob.length}` } }),
    () => new Promise(() => {}),
    async () => new Response("", { status: 500 }),
  ];
  const ask = (a, b, signal) => (first.length ? first.shift()() : s.ask(a, b, signal));
  assert.equal(sha(await read(O.reader(file, ask, 0, N - 1, { waits: [1, 1, 1], silent: 30 }))), v.three_pieces.content_sha256);
  const down = O.reader(file, async () => new Response("", { status: 500 }), 0, N - 1, { waits: [1] });
  await assert.rejects(read(down), /busy/);
});

test("worker: says whether a download still runs, and says so when it cannot start", async () => {
  const { file } = await O.open(blob.slice(0, O.FIRST), blob.length, LINK);
  const w = runWorker(server(blob).ask);
  const said = [];
  const p = page("p1", "https://p.example/f/f_abc", { code: CODE, id: "f_abc", type: "", name: "a.zip", file }, said);
  w.clients.push(p);
  const live = () => { w.on.message({ source: p, data: { orch: 1, here: CODE }, ports: [] }); return said.at(-1).live; };
  assert.equal(live(), false);
  const r = await w.get(`/f/f_abc/open/${CODE}/save`, {}, "p1");
  assert.equal(live(), true);
  await r.arrayBuffer();
  await new Promise((ok) => setTimeout(ok, 5));
  assert.equal(live(), false);
  const lost = [];
  const w2 = runWorker(server(blob).ask);
  w2.clients.push(page("p1", "https://p.example/f/f_abc", null, lost));
  assert.equal((await w2.get(`/f/f_abc/open/${CODE}/save`, {}, "p1")).status, 404);
  await new Promise((ok) => setTimeout(ok, 5));
  assert.equal(lost.at(-1).failed, "line");
});

test("worker: a file replaced while it plays is said once, and the player gets no more", async () => {
  const { file } = await O.open(blob.slice(0, O.FIRST), blob.length, LINK);
  const w = runWorker(server(seal(big, "x", "video/mp4", LINK, crypto.randomBytes(32), crypto.randomBytes(12))).ask);
  const said = [];
  w.clients.push(page("p1", "https://p.example/f/f_abc", { code: CODE, id: "f_abc", type: "video/mp4", name: "a.mp4", file }, said));
  const r = await w.get(`/f/f_abc/open/${CODE}/play`, { range: "bytes=0-" }, "p1");
  await assert.rejects(r.arrayBuffer());
  await new Promise((ok) => setTimeout(ok, 5));
  assert.deepEqual(said.filter((m) => m.failed).map((m) => m.failed), ["changed"]);
  assert.equal((await w.get(`/f/f_abc/open/${CODE}/play`, { range: "bytes=0-" }, "p1")).status, 410);
});

test("worker: takes a file only from its own page, and plays no type a browser runs as a page", async () => {
  const { file } = await O.open(blob.slice(0, O.FIRST), blob.length, LINK);
  const w = runWorker(server(blob).ask);
  const open = { code: CODE, id: "f_abc", type: "video/mp4", name: "a.mp4", file };
  const send = (url, o) => new Promise((ok) => { const c = new MessageChannel(); c.port1.onmessage = (e) => { ok(e.data.ok); c.port1.close(); }; w.on.message({ data: { orch: 1, open: o }, source: { url }, ports: [c.port2] }); });
  assert.equal(await send("https://p.example/a/evil/", open), false); // an app on the same site
  assert.equal(await send("https://p.example/f/f_other", open), false);
  assert.equal((await w.get(`/f/f_abc/open/${CODE}/play`)).status, 404);
  assert.equal(await send("https://p.example/f/f_abc", { ...open, type: "text/html" }), true);
  assert.equal((await w.get(`/f/f_abc/open/${CODE}/play`)).status, 404);
  assert.equal(await send("https://p.example/f/f_abc", open), true);
  const r = await w.get(`/f/f_abc/open/${CODE}/play`, { range: "bytes=0-1" });
  assert.equal(r.status, 206);
  assert.equal(r.headers.get("content-length"), "2");
  assert.ok(Buffer.from(await r.arrayBuffer()).equals(Buffer.from(big.subarray(0, 2))));
});
require("../../relay/web/frame.test.js"); // the relay reads the same format; no other CI step runs its test
