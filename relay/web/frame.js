/* The web app's page frame (ORCH-4143, proposal section 6): a page, a folder of pages or a published file shown
   inside the app with no way out. The relay serves this document with its own rules: a sandbox without
   allow-same-origin (an origin of its own, no cookies, no storage of the app), only this script may run (the page's
   own scripts never do), nothing may be sent but the fetch of a published file, no forms, no base. The app sends the
   page (or the published file's address and key) by message; this script draws it and, while comments are on, says
   where a click landed (a selector, the words there, the scroll offset, the page width and the spot). */
(function () {
  'use strict';
  var parentOrigin = location.origin; // the relay: the only window that may talk to this frame
  var mode = false, pins = [], urls = [], layer = null;
  function post(m) { parent.postMessage(m, parentOrigin); }

  // ---- OPF1 and OPF2, the published file formats (contracts/crypto.md, PublishPage.swift) ----
  function b64u(s) {
    s = s.replace(/-/g, '+').replace(/_/g, '/'); while (s.length % 4) s += '=';
    var b = atob(s), out = new Uint8Array(b.length);
    for (var i = 0; i < b.length; i++) out[i] = b.charCodeAt(i);
    return out;
  }
  function u32(b, i) { return ((b[i] << 24) >>> 0) + (b[i + 1] << 16) + (b[i + 2] << 8) + b[i + 3]; }
  async function opf1(blob, keyBytes) {
    var magic = new TextEncoder().encode('OPF1');
    if (blob.length < 32 || keyBytes.length !== 32) throw new Error('broken');
    for (var i = 0; i < 4; i++) if (blob[i] !== magic[i]) throw new Error('broken');
    var key = await crypto.subtle.importKey('raw', keyBytes, 'AES-GCM', false, ['decrypt']);
    var plain = new Uint8Array(await crypto.subtle.decrypt({ name: 'AES-GCM', iv: blob.subarray(4, 16), additionalData: magic }, key, blob.subarray(16)));
    var n = u32(plain, 0);
    if (n < 1 || n > 65536 || 4 + n > plain.length) throw new Error('broken');
    var head = JSON.parse(new TextDecoder().decode(plain.subarray(4, 4 + n)));
    if (typeof head.name !== 'string' || typeof head.type !== 'string' || head.size !== plain.length - 4 - n) throw new Error('broken');
    return { name: head.name, type: head.type, bytes: plain.subarray(4 + n) };
  }
  // OPF2: in pieces of 1 MB, each locked on its own (ORCH-5321). The link's key opens the inner key, that the rest.
  async function opf2(blob, keyBytes) {
    var P = 1048576, aes = { name: 'AES-GCM' };
    if (blob.length < 68 || keyBytes.length !== 32) throw new Error('broken');
    var iv = function (k) { var b = new Uint8Array(12); new DataView(b.buffer).setUint32(8, k); return b; };
    var open = async function (key, n, aad, data) { return new Uint8Array(await crypto.subtle.decrypt({ name: 'AES-GCM', iv: n, additionalData: aad }, key, data)); };
    var link = await crypto.subtle.importKey('raw', keyBytes, aes, false, ['decrypt']);
    var key = await crypto.subtle.importKey('raw', await open(link, blob.subarray(4, 16), blob.subarray(0, 4), blob.subarray(16, 64)), aes, false, ['decrypt']);
    var h = u32(blob, 64), at = 68 + h;
    if (h < 17 || h > 65552 || blob.length < at) throw new Error('broken');
    var head = JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(await open(key, iv(0), blob.subarray(0, 68), blob.subarray(68, at))));
    var n = Math.ceil(head.size / P);
    if (typeof head.name !== 'string' || typeof head.type !== 'string' || !Number.isSafeInteger(head.size) || head.size < 0 || blob.length !== at + head.size + 16 * n) throw new Error('broken');
    var bind = new Uint8Array(await crypto.subtle.digest('SHA-256', blob.subarray(0, at))), bytes = new Uint8Array(head.size);
    for (var i = 0; i < n; i++) bytes.set(await open(key, iv(i + 1), bind, blob.subarray(at + i * (P + 16), at + (i + 1) * (P + 16))), i * P);
    return { name: head.name, type: head.type, bytes: bytes };
  }
  function bundle(data) {
    var m = u32(data, 0);
    if (m < 1 || m > 1048576 || 4 + m > data.length) throw new Error('broken');
    var idx = JSON.parse(new TextDecoder().decode(data.subarray(4, 4 + m)));
    if (idx.v !== 1 || typeof idx.entry !== 'string' || !Array.isArray(idx.files) || !idx.files.length || idx.files.length > 2000) throw new Error('broken');
    var at = 4 + m, files = {};
    idx.files.forEach(function (f) {
      if (typeof f.path !== 'string' || typeof f.type !== 'string' || !(f.size >= 0) || at + f.size > data.length) throw new Error('broken');
      files[f.path] = { type: f.type, data: data.subarray(at, at + f.size) }; at += f.size;
    });
    if (!files[idx.entry] || !/\.html?$/i.test(idx.entry)) throw new Error('broken');
    return { entry: idx.entry, files: files };
  }
  function blobUrl(bytes, type) { var u = URL.createObjectURL(new Blob([bytes], { type: type })); urls.push(u); return u; }

  // ---- drawing a page: its scripts, frames, forms and refreshes out; a folder's own files from blob addresses ----
  function show(html, files, dir) {
    urls.forEach(URL.revokeObjectURL); urls = [];
    // handlers taken out of the text first: the frame's rules would block them anyway, but the browser complains
    // already while parsing; what this misses is removed below and blocked by the rules all the same
    html = String(html);
    for (var k = 0, was = ''; k < 20 && was !== html; k++) { was = html; html = html.replace(/(<[^>]*?)\s+on[a-z]+\s*=\s*("[^"]*"|'[^']*'|[^\s>]+)/gi, '$1'); }
    var doc = new DOMParser().parseFromString(html, 'text/html');
    doc.querySelectorAll('script, noscript, iframe, frame, frameset, object, embed, base, meta[http-equiv], form, portal').forEach(function (n) { n.remove(); });
    doc.querySelectorAll('*').forEach(function (el) {
      for (var i = el.attributes.length - 1; i >= 0; i--) { var a = el.attributes[i].name; if (/^on/i.test(a)) el.removeAttribute(a); }
    });
    if (files) {
      var resolve = function (ref) {
        if (!ref || /^[a-z][a-z0-9+.-]*:/i.test(ref) || ref.charAt(0) === '#') return null;
        var parts = (dir ? dir.split('/') : []).concat(ref.split(/[?#]/)[0].split('/')), out = [];
        parts.forEach(function (p) { if (p === '..') out.pop(); else if (p && p !== '.') out.push(p); });
        var f = files[out.join('/')];
        return f ? blobUrl(f.data, f.type) : null;
      };
      doc.querySelectorAll('img[src], source[src], video[src], audio[src]').forEach(function (el) { var u = resolve(el.getAttribute('src')); if (u) el.setAttribute('src', u); });
      doc.querySelectorAll('link[rel~=stylesheet][href]').forEach(function (el) { var u = resolve(el.getAttribute('href')); if (u) el.setAttribute('href', u); });
    }
    // links do not leave the frame (the app's rules refuse other frames anyway): they only show where they point
    doc.querySelectorAll('a[href]').forEach(function (a) { a.setAttribute('title', a.getAttribute('href')); a.removeAttribute('href'); a.removeAttribute('target'); a.setAttribute('data-link', ''); });
    document.replaceChild(document.adoptNode(doc.documentElement), document.documentElement);
    layer = null; draw();
  }
  function showText(words) {
    document.body.textContent = '';
    var p = document.createElement('p'); p.textContent = words; p.className = 'orch-frame-note';
    document.body.appendChild(p);
  }
  function showImage(bytes, type, name) {
    document.body.textContent = '';
    var img = document.createElement('img'); img.alt = name || ''; img.src = blobUrl(bytes, type);
    img.style.maxWidth = '100%';
    document.body.appendChild(img);
    layer = null; draw();
  }
  async function openPub(blobAddr, key) {
    var r;
    try { r = await fetch(blobAddr, { credentials: 'omit', cache: 'no-store', referrerPolicy: 'no-referrer' }); } catch (_) { return showText("Can't reach the server. Check your connection, then try again."); }
    if (r.status === 404 || r.status === 410) return showText('This page is no longer available.');
    if (!r.ok) return showText('This page could not be opened. The link may be wrong or the file broken.');
    try {
      var blob = new Uint8Array(await r.arrayBuffer());
      var f = await (blob[3] === 0x32 ? opf2 : opf1)(blob, b64u(key)); // "OPF2" or "OPF1"
      blob = null;
      if (f.type === 'application/vnd.orch.bundle') {
        var b = bundle(f.bytes), dir = b.entry.split('/').slice(0, -1).join('/');
        return show(new TextDecoder().decode(b.files[b.entry].data), b.files, dir);
      }
      if (/^text\/html/.test(f.type)) return show(new TextDecoder().decode(f.bytes));
      if (/^image\/(png|jpeg|gif|webp)$/.test(f.type)) return showImage(f.bytes, f.type, f.name);
      return showText(f.name + ' opens on the computer.');
    } catch (_) { return showText('This page could not be opened. The link may be wrong or the file broken.'); }
  }

  // ---- comment pins: where a click lands, and the numbered marks (drawn in the page, they scroll with it) ----
  function selectorOf(el) {
    var parts = [];
    while (el && el.nodeType === 1 && el !== document.documentElement && parts.length < 8) {
      if (el.id) { parts.unshift('#' + CSS.escape(el.id)); break; }
      var tag = el.tagName.toLowerCase(), i = 1, s = el;
      while ((s = s.previousElementSibling)) if (s.tagName === el.tagName) i++;
      parts.unshift(tag + ':nth-of-type(' + i + ')');
      el = el.parentElement;
    }
    return parts.join(' > ');
  }
  function draw() {
    if (!document.body) return;
    if (!layer || !layer.isConnected) {
      layer = document.createElement('div');
      layer.style.cssText = 'position:absolute;left:0;top:0;width:0;height:0;z-index:2147483647;';
      document.body.appendChild(layer);
    }
    layer.textContent = '';
    pins.forEach(function (p) {
      var m = document.createElement('span');
      m.textContent = String(p.n);
      m.style.cssText = 'position:absolute;width:24px;height:24px;margin:-12px 0 0 -12px;border-radius:50%;background:#61d5b8;color:#092b23;font:600 13px/24px system-ui,sans-serif;text-align:center;box-shadow:0 0 0 2px #092b23;pointer-events:none;';
      m.style.left = p.x + 'px'; m.style.top = p.y + 'px';
      layer.appendChild(m);
    });
    document.documentElement.style.cursor = mode ? 'crosshair' : '';
  }
  document.addEventListener('click', function (e) {
    var a = e.target.closest && e.target.closest('a[href], a[data-link]');
    if (a) e.preventDefault();
    if (!mode) return;
    e.preventDefault();
    var el = e.target.nodeType === 1 ? e.target : e.target.parentElement;
    var quote = (el && el.textContent || '').replace(/\s+/g, ' ').trim().slice(0, 160);
    post({ kind: 'place', selector: selectorOf(el), quote: quote, offset: Math.round(scrollY), width: innerWidth, x: e.pageX, y: e.pageY });
  }, true);
  document.addEventListener('submit', function (e) { e.preventDefault(); }, true);

  window.addEventListener('message', function (e) {
    if (e.source !== parent || e.origin !== parentOrigin || !e.data || typeof e.data !== 'object') return;
    var d = e.data;
    if (d.kind === 'html' && typeof d.html === 'string') show(d.html);
    else if (d.kind === 'pub' && typeof d.blob === 'string' && typeof d.key === 'string' && /^https?:\/\//.test(d.blob)) openPub(d.blob, d.key);
    else if (d.kind === 'mode') { mode = !!d.on; draw(); }
    else if (d.kind === 'pins' && Array.isArray(d.pins)) { pins = d.pins.filter(function (p) { return p && isFinite(p.x) && isFinite(p.y) && isFinite(p.n); }).slice(0, 50); draw(); }
  });
  post({ kind: 'ready' });
})();
