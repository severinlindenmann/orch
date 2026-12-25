// Service worker of /f/ (ORCH-5321): gives the file page's player and its download the opened file, piece by piece.
// It answers only /f/<id>/open/<code>/play and .../save; every other request goes to the server untouched. The page
// makes the code (random) and sends the file's inner key as a key object nobody can read out; the key in the link never
// comes here. It is kept in memory only: when the browser stopped this worker in between, it asks the page again.
"use strict";

const PATH = /^\/f\/([A-Za-z0-9_-]{1,64})\/open\/([A-Za-z0-9_-]{22})\/(play|save)$/;
// what may be shown under this address: never a type a browser would run as a page
const PLAY = /^(?:video\/(?:mp4|webm|quicktime)|audio\/(?:mpeg|mp4|wav|ogg|flac|aac))$/;

// "bytes=a-b" against size bytes: [from, to], null for the whole file, false when it lies outside.
function rangeOf(h, size) {
  const m = /^bytes=(\d*)-(\d*)$/.exec((h || "").trim());
  if (!m || (m[1] === "" && m[2] === "") || size === 0) return null; // an empty file has no part to give
  if (m[1] === "") return +m[2] > 0 ? [Math.max(size - +m[2], 0), size - 1] : false;
  const from = +m[1];
  if (from >= size) return false;
  const to = m[2] === "" ? size - 1 : Math.min(+m[2], size - 1);
  return to < from ? null : [from, to];
}

// The name for "Save": no quotes, line breaks or folders can come out of it.
function savedAs(name) {
  const clean = String(name || "file").replace(/[\\/\u0000-\u001f\u007f]/g, "_").replace(/[\ud800-\udfff]/g, (c, i, s) => {
    const n = c < "\udc00" ? s.charAt(i + 1) >= "\udc00" && s.charAt(i + 1) <= "\udfff" : s.charAt(i - 1) >= "\ud800" && s.charAt(i - 1) < "\udc00";
    return n ? c : "_";
  });
  const enc = encodeURIComponent(clean).replace(/['()*]/g, (c) => "%" + c.charCodeAt(0).toString(16).toUpperCase());
  return "attachment; filename=\"" + clean.replace(/[^A-Za-z0-9._ -]/g, "_") + "\"; filename*=UTF-8''" + enc;
}

if (typeof module !== "undefined" && module.exports) module.exports = { rangeOf, savedAs, PATH, PLAY };

if (typeof ServiceWorkerGlobalScope !== "undefined") {
  const files = new Map(); // code -> {id, name, type, file}
  const saving = new Set(); // codes of the downloads this worker is writing now

  self.addEventListener("install", () => self.skipWaiting());
  self.addEventListener("activate", (e) => e.waitUntil(self.clients.claim()));

  // only the file page of this very file may hand one over (other pages of this site, such as apps, may not)
  const isPage = (client, id) => !!client && new URL(client.url).pathname.replace(/\/$/, "") === "/f/" + id;
  function take(client, m) {
    if (!m || !m.file || !isPage(client, m.id) || !/^[A-Za-z0-9_-]{22}$/.test(m.code)) return null;
    const known = { id: m.id, name: m.name, type: m.type, file: m.file };
    files.set(m.code, known);
    return known;
  }

  self.addEventListener("message", (e) => {
    const m = e.data;
    if (!m || m.orch !== 1) return;
    // the page says "still here" now and then: that keeps the worker up, and the answer says whether a download still runs
    if (m.here && e.source) e.source.postMessage({ orch: 1, code: m.here, live: saving.has(m.here) });
    if (m.open) {
      const ok = !!take(e.source, m.open);
      if (e.ports[0]) e.ports[0].postMessage({ ok });
    }
    if (m.close && files.has(m.close) && isPage(e.source, files.get(m.close).id)) files.delete(m.close);
  });

  function askOne(client, code) {
    return new Promise((done) => {
      const c = new MessageChannel();
      const end = (known) => { clearTimeout(t); c.port1.close(); done(known); };
      const t = setTimeout(end, 4000, null);
      c.port1.onmessage = (e) => end(take(client, e.data));
      client.postMessage({ orch: 1, need: code }, [c.port2]);
    });
  }
  async function find(id, code, clientId) {
    const known = files.get(code);
    if (known) return known.id === id ? known : null;
    const own = clientId ? await self.clients.get(clientId) : null;
    const pages = isPage(own, id) ? [own]
      : (await self.clients.matchAll({ type: "window", includeUncontrolled: true })).filter((c) => isPage(c, id));
    return (await Promise.all(pages.map((c) => askOne(c, code)))).find(Boolean) || null;
  }

  async function answer(req, id, code, what, clientId) {
    const known = await find(id, code, clientId);
    const tell = async (msg) => {
      for (const c of await self.clients.matchAll({ type: "window", includeUncontrolled: true })) {
        if (isPage(c, id)) c.postMessage({ orch: 1, code, ...msg });
      }
    };
    const none = (status) => {
      if (what === "save") tell({ failed: status === 410 ? "changed" : "line" });
      return new Response("", { status, headers: { "cache-control": "no-store" } });
    };
    if (!known || (what === "play" && !PLAY.test(known.type))) return none(404);
    if (known.gone) return none(410); // replaced meanwhile: a player would ask again and again
    const { file } = known;
    const range = what === "play" ? rangeOf(req.headers.get("range"), file.size) : null;
    if (range === false) return new Response("", { status: 416, headers: { "content-range": "bytes */" + file.size } });
    const [from, to] = range || [0, file.size - 1];
    const over = (msg) => { saving.delete(code); if (what === "save") tell(msg); };
    if (what === "save") saving.add(code);
    const pieces = OPF2.reader(file, (a, b, signal) =>
      fetch("/f/" + id + "/blob", { cache: "no-store", credentials: "omit", signal, headers: { Range: "bytes=" + a + "-" + b } }), from, to);
    let sent = 0;
    let stopped = false;
    const body = new ReadableStream({
      async pull(c) { // one piece at a time, only when the player or the disk takes more
        try {
          const b = await pieces.next();
          if (stopped) return;
          if (b === null) { c.close(); over({ done: true }); return; }
          c.enqueue(b);
          sent += b.length;
          if (what === "save") tell({ sent });
        } catch (e) {
          if (stopped) return;
          if (e.message === OPF2.CHANGED) known.gone = true;
          saving.delete(code);
          await tell({ failed: known.gone ? "changed" : "line" }); // before the player's own error, which knows no reason
          c.error(e);
        }
      },
      cancel() { stopped = true; pieces.stop(); over({ failed: "stopped" }); },
    });
    const h = {
      "content-type": what === "play" ? known.type : "application/octet-stream",
      "content-length": String(to - from + 1),
      "cache-control": "no-store",
      "x-content-type-options": "nosniff",
      "content-security-policy": what === "play" ? "default-src 'none'; sandbox" : "default-src 'none'",
    };
    if (what === "save") h["content-disposition"] = savedAs(known.name);
    else h["accept-ranges"] = "bytes";
    if (range) h["content-range"] = "bytes " + from + "-" + to + "/" + file.size;
    return new Response(body, { status: range ? 206 : 200, headers: h });
  }

  self.addEventListener("fetch", (e) => {
    const u = new URL(e.request.url);
    const m = u.origin === self.location.origin && e.request.method === "GET" && PATH.exec(u.pathname);
    if (m) e.respondWith(answer(e.request, m[1], m[2], m[3], e.clientId));
  });
}
