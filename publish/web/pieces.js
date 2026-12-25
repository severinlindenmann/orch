// The file format in pieces (crypto.md, OPF2, ORCH-5321): opens any part of a shared file without the rest.
// Part of /_/file.js and of the service worker /f/worker.js (src/web.rs puts it in front of both), and loaded by node --test.
"use strict";

const OPF2 = (function () {
  const PIECE = 1048576;
  const TAG = 16;
  const HEAD_MAX = 68 + 65536 + TAG; // the longest start of a blob, up to the first piece
  const FIRST = HEAD_MAX + PIECE + TAG; // the first read: the header and the whole first piece
  const FAIL = "wrong key or broken file";
  const CHANGED = "the file changed";

  // IV k: the number k in 12 bytes, big-endian. 0 = the header, i + 1 = piece i.
  function iv(k) {
    const b = new Uint8Array(12);
    new DataView(b.buffer).setUint32(8, k, false);
    return b;
  }
  const isPieces = (b) => b.length >= 4 && b[0] === 0x4f && b[1] === 0x50 && b[2] === 0x46 && b[3] === 0x32;
  const count = (size) => Math.ceil(size / PIECE);

  // start: the first bytes of the blob (FIRST, or all of a smaller one); total: the length of the whole blob; key: 32 bytes.
  // Returns {header, file}; file = {key, bind, at, size, total} opens the pieces and can be sent to the worker.
  async function open(start, total, key, subtle) {
    subtle = subtle || globalThis.crypto.subtle;
    try {
      if (!isPieces(start) || key.length !== 32 || start.length < 68) throw new Error("start");
      const link = await subtle.importKey("raw", key, { name: "AES-GCM" }, false, ["decrypt"]);
      const inner = await subtle.decrypt({ name: "AES-GCM", iv: start.slice(4, 16), additionalData: start.slice(0, 4), tagLength: 128 }, link, start.slice(16, 64));
      if (inner.byteLength !== 32) throw new Error("inner key");
      const file = { key: await subtle.importKey("raw", inner, { name: "AES-GCM" }, false, ["decrypt"]) };
      const h = new DataView(start.buffer, start.byteOffset + 64, 4).getUint32(0, false);
      if (h < 1 + TAG || h > 65536 + TAG || start.length < 68 + h) throw new Error("header length");
      const text = await subtle.decrypt({ name: "AES-GCM", iv: iv(0), additionalData: start.slice(0, 68), tagLength: 128 }, file.key, start.slice(68, 68 + h));
      const header = JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(text));
      if (header === null || typeof header !== "object" || !Number.isSafeInteger(header.size) || header.size < 0) throw new Error("size");
      file.at = 68 + h;
      file.size = header.size;
      file.total = file.at + file.size + TAG * count(file.size);
      if (total !== file.total) throw new Error("length");
      file.bind = new Uint8Array(await subtle.digest("SHA-256", start.slice(0, file.at)));
      return { header, file };
    } catch (e) {
      throw new Error(FAIL);
    }
  }

  // Piece i from its locked bytes.
  async function piece(file, i, locked, subtle) {
    subtle = subtle || globalThis.crypto.subtle;
    try {
      return new Uint8Array(await subtle.decrypt({ name: "AES-GCM", iv: iv(i + 1), additionalData: file.bind, tagLength: 128 }, file.key, locked));
    } catch (e) {
      throw new Error(FAIL);
    }
  }

  // Reads the file bytes from..to (both included) piece by piece: next() gives the next bytes, null at the end.
  // ask(from, to, signal) fetches a byte range of the blob. One request for all of it, read only as fast as next() is
  // called; a broken line goes on from the piece it stopped at. start: bytes from the front of the blob already here.
  function reader(file, ask, from, to, opts) {
    const o = opts || {};
    const last = Math.floor(to / PIECE);
    const waits = o.waits || [500, 1500, 4000];
    let i = Math.floor(from / PIECE);
    let body = null;
    let left = []; // bytes that came in and belong to the next piece
    let have = 0;
    let tries = 0;
    let stopped = false;
    let ctl = null;
    const at = (n) => Math.min(file.at + n * (PIECE + TAG), file.total);
    // a line that went silent (the phone changed networks) neither answers nor ends: cut it, next() dials again
    function timed(p) {
      let t;
      const late = new Promise((_, no) => { t = setTimeout(() => { ctl.abort(); no(new Error("the line is silent")); }, o.silent || 45000); });
      return Promise.race([p, late]).finally(() => clearTimeout(t));
    }
    async function connect() {
      ctl = new AbortController();
      const res = await timed(ask(at(i), at(last + 1) - 1, ctl.signal));
      if (res.status !== 206) {
        ctl.abort();
        const e = new Error(res.status >= 500 || res.status === 429 || res.status === 408 ? "busy" : CHANGED);
        e.gone = e.message === CHANGED;
        throw e;
      }
      const m = /^bytes (\d+)-\d+\/(\d+)$/.exec(res.headers.get("content-range") || "");
      if (!m || +m[1] !== at(i) || +m[2] !== file.total) {
        ctl.abort();
        const e = new Error(CHANGED);
        e.gone = true;
        throw e;
      }
      body = res.body.getReader();
      left = [];
      have = 0;
    }
    async function locked(n) {
      if (!body) await connect();
      while (have < n) {
        const r = await timed(body.read());
        if (r.done) throw new Error("the line broke");
        left.push(r.value);
        have += r.value.length;
      }
      const out = new Uint8Array(n);
      let p = 0;
      while (p < n) {
        const b = left[0];
        const take = Math.min(b.length, n - p);
        out.set(b.subarray(0, take), p);
        p += take;
        if (take === b.length) left.shift();
        else left[0] = b.subarray(take);
      }
      have -= n;
      return out;
    }
    function drop() {
      if (ctl) ctl.abort();
      body = null;
    }
    async function next() {
      if (stopped || i > last || file.size === 0) return null;
      const n = at(i + 1) - at(i);
      let b;
      if (o.start && o.start.length >= at(i + 1)) b = o.start.slice(at(i), at(i + 1));
      while (!b) {
        try {
          b = await locked(n);
          tries = 0;
        } catch (e) {
          drop();
          if (stopped) return null;
          if (e.gone || tries >= waits.length) throw e;
          await new Promise((ok) => setTimeout(ok, waits[tries++]));
          if (stopped) return null;
        }
      }
      let plain;
      try {
        plain = await piece(file, i, b, o.subtle);
      } catch (e) {
        drop();
        throw new Error(CHANGED); // the header opened, so the key is right: another file took its place
      }
      const base = i * PIECE;
      i++;
      if (i > last) drop();
      return plain.subarray(Math.max(from - base, 0), Math.min(to - base + 1, plain.length));
    }
    return { next, stop() { stopped = true; drop(); } };
  }

  // Everything in one go, for a blob that is here already.
  async function openAll(blob, key, subtle) {
    const { header, file } = await open(blob, blob.length, key, subtle);
    const content = new Uint8Array(file.size);
    for (let i = 0; i < count(file.size); i++) {
      const a = file.at + i * (PIECE + TAG);
      content.set(await piece(file, i, blob.slice(a, Math.min(a + PIECE + TAG, file.total)), subtle), i * PIECE);
    }
    return { header, content };
  }

  return { PIECE, TAG, FIRST, FAIL, CHANGED, isPieces, open, piece, reader, openAll };
})();

if (typeof module !== "undefined" && module.exports) module.exports = OPF2;
