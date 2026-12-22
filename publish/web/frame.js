// /_/frame.html: runs inside <iframe sandbox="allow-scripts"> on the file page (opaque origin, so it cannot
// reach the parent page, its #k= key, cookies or storage). When the server has a frame address of its own
// (ORCH_PUBLISH_FRAME_URL, ORCH-4147) it runs there instead, inline, with allow-same-origin: another origin than the
// file page, so embedded video players get a real origin and the page still cannot reach the file page. The parent posts the decrypted files once:
// {entry, files: [{path, type, bytes}]}. Relative URLs in the page, its CSS and fetch()/XHR calls are
// served from those files via blob: URLs. Links to other .html files of the folder open them in place, its other files
// download, #links scroll, a file that is not there says so (ORCH-4822); links to other sites open in a new tab (a
// site loaded inside this frame is blocked by the file page's CSP; ORCH-4145).
"use strict";
(function () {
  if (window.parent === window) return;
  // The file page's origin on the frame's own address (the server fills it in); "" on the public URL (opaque).
  const PARENT = "__PARENT_ORIGIN__";
  const TYPES = {
    html: "text/html", htm: "text/html", css: "text/css", js: "text/javascript", mjs: "text/javascript",
    json: "application/json", svg: "image/svg+xml", png: "image/png", jpg: "image/jpeg", jpeg: "image/jpeg",
    gif: "image/gif", webp: "image/webp", avif: "image/avif", ico: "image/x-icon", woff: "font/woff",
    woff2: "font/woff2", ttf: "font/ttf", otf: "font/otf", mp4: "video/mp4", webm: "video/webm", mp3: "audio/mpeg",
    wav: "audio/wav", ogg: "audio/ogg", txt: "text/plain", csv: "text/csv", xml: "application/xml",
    pdf: "application/pdf",
  };
  const files = Object.create(null);
  const urls = Object.create(null);
  let done = false;

  const dir = (p) => p.slice(0, p.lastIndexOf("/") + 1);
  const ext = (p) => p.slice(p.lastIndexOf(".") + 1).toLowerCase();

  // A reference from the file `base` to a file of the folder, or null (other site, data:, missing).
  function resolve(base, ref) {
    if (!ref || /^(?:[a-z][a-z0-9+.-]*:|\/\/|#)/i.test(ref)) return null;
    ref = ref.split("#")[0].split("?")[0];
    const out = [];
    (ref.charAt(0) === "/" ? ref.slice(1) : dir(base) + ref).split("/").forEach(function (s) {
      if (s === "..") out.pop();
      else if (s !== "." && s !== "") out.push(s);
    });
    let p;
    try { p = decodeURIComponent(out.join("/")); } catch (e) { return null; }
    return p in files ? p : null;
  }
  function css(base, text) {
    return text
      .replace(/url\(\s*(['"]?)([^'")]+)\1\s*\)/g, function (m, q, ref) { const p = resolve(base, ref); return p ? 'url("' + url(p) + '")' : m; })
      .replace(/@import\s+(['"])([^'"]+)\1/g, function (m, q, ref) { const p = resolve(base, ref); return p ? '@import "' + url(p) + '"' : m; });
  }
  function url(p) {
    if (urls[p] === undefined) {
      urls[p] = "";
      const f = files[p];
      const body = ext(p) === "css" ? css(p, new TextDecoder().decode(f.bytes)) : f.bytes;
      urls[p] = URL.createObjectURL(new Blob([body], { type: TYPES[ext(p)] || "application/octet-stream" }));
    }
    return urls[p];
  }

  // fetch() and XHR: the document URL is /_/frame.html, so "data.json" arrives as /_/data.json (or under <base>).
  const here = new URL(location.href);
  function inBundle(u) {
    let abs;
    try { abs = new URL(typeof u === "string" ? u : (u && u.url) || String(u), document.baseURI); } catch (e) { return null; }
    if (abs.protocol !== here.protocol || abs.host !== here.host || abs.pathname.indexOf("/_/") !== 0) return null;
    let p;
    try { p = decodeURIComponent(abs.pathname.slice(3)); } catch (e) { return null; }
    return p in files ? p : null;
  }
  const realFetch = window.fetch.bind(window);
  window.fetch = function (input, init) {
    const p = inBundle(input);
    if (!p) return realFetch(input, init);
    return Promise.resolve(new Response(new Blob([files[p].bytes]), { status: 200, headers: { "content-type": TYPES[ext(p)] || "application/octet-stream" } }));
  };
  const open = XMLHttpRequest.prototype.open;
  XMLHttpRequest.prototype.open = function (method, u) {
    const p = inBundle(u);
    const args = Array.prototype.slice.call(arguments);
    if (p) args[1] = url(p);
    return open.apply(this, args);
  };

  // Links are sorted when they are clicked, so ones the page's own script made later count too (ORCH-4822). Followed
  // as they are, all but the outside ones would load <this server>/_/<name> into the frame: "refused to connect".
  // null: not ours to handle (javascript:, blob:, data:).
  const OUTSIDE = /^(?:https?:|mailto:|tel:|\/\/)/i;
  function sort(path, a) {
    const href = (a.getAttribute("href") || "").trim();
    if (OUTSIDE.test(href)) return { kind: "outside" };
    if (/^[a-z][a-z0-9+.-]*:/i.test(href)) return null;
    const at = href.indexOf("#");
    const hash = at < 0 ? "" : href.slice(at);
    const ref = href.split("#")[0].split("?")[0];
    if (!ref) return { kind: "jump", hash: hash };
    // like a web server: a link to a folder is its index.html
    const p = resolve(path, ref) || resolve(path, ref.replace(/\/?$/, "/index.html"));
    if (p && /\.html?$/i.test(p) && !a.hasAttribute("download")) return { kind: p === path && hash ? "jump" : "page", path: p, hash: hash };
    if (p) return { kind: "file", path: p };
    // the page's own <base> points to another site: so does the link
    if (new URL(document.baseURI).host !== here.host) return { kind: "outside" };
    return { kind: "missing", name: ref };
  }
  function newTab(a) {
    a.setAttribute("target", "_blank");
    a.setAttribute("rel", "noopener noreferrer");
  }
  const link = (e) => e.composedPath().find((n) => n.matches && n.matches("a[href],area[href]"));

  // Before the page's own click code: what the browser then follows by itself. An outside link opens in a new tab with
  // no handle on this frame. A file of the folder downloads; a tab of its own would inherit this frame's sandbox, and
  // Chrome shows no PDF in there.
  function prepare(path, e) {
    const a = link(e);
    const to = a && sort(path, a);
    if (!to) return;
    if (to.kind === "outside") newTab(a);
    else if (to.kind === "file") {
      a.setAttribute("download", a.getAttribute("download") || to.path.slice(dir(to.path).length));
      a.setAttribute("href", URL.createObjectURL(new Blob([files[to.path].bytes], { type: TYPES[ext(to.path)] || "application/octet-stream" })));
      a.removeAttribute("target");
    }
  }
  // After the page's own click code, unless that handled the click: pages, jumps and missing files stay in the frame.
  function follow(path, e) {
    const a = !e.defaultPrevented && link(e);
    const to = a && sort(path, a);
    if (!to || to.kind === "outside" || to.kind === "file") return;
    e.preventDefault();
    if (to.kind === "page") render(to.path, to.hash);
    else if (to.kind === "jump") jump(to.hash);
    else missing(to.name);
  }
  // The document's own address, whatever <base> says; as a click does it, so the same link scrolls again.
  const jump = (hash) => location.assign(location.href.split("#")[0] + (hash || "#"));
  let note = null;
  function missing(name) {
    try { name = decodeURIComponent(name); } catch (e) { /* shown as written */ }
    if (note) note.remove();
    const n = note = document.createElement("div");
    n.setAttribute("role", "status");
    n.setAttribute("style", "all:initial;position:fixed;z-index:2147483647;left:16px;right:16px;bottom:16px;margin:0 auto;max-width:480px;box-sizing:border-box;padding:12px 16px;border:1px solid;border-radius:8px;background:Canvas;color:CanvasText;font:15px/1.4 system-ui,sans-serif;overflow-wrap:anywhere");
    document.documentElement.appendChild(n);
    n.textContent = "“" + name + "” was not shared with this page. Ask the person who sent you the link for it.";
    setTimeout(function () { n.remove(); }, 8000);
  }

  function rewrite(path) {
    const doc = new DOMParser().parseFromString(new TextDecoder().decode(files[path].bytes), "text/html");
    const attr = function (sel, a) {
      doc.querySelectorAll(sel).forEach(function (n) {
        const p = resolve(path, n.getAttribute(a));
        if (p) n.setAttribute(a, url(p));
      });
    };
    attr("script[src],img[src],source[src],audio[src],video[src],track[src],embed[src],input[src]", "src");
    attr("link[href]", "href");
    attr("video[poster]", "poster");
    attr("object[data]", "data");
    doc.querySelectorAll("img[srcset],source[srcset]").forEach(function (n) {
      n.setAttribute("srcset", n.getAttribute("srcset").split(",").map(function (part) {
        const bits = part.trim().split(/\s+/);
        const p = resolve(path, bits[0]);
        if (p) bits[0] = url(p);
        return bits.join(" ");
      }).join(", "));
    });
    doc.querySelectorAll("style").forEach(function (n) { n.textContent = css(path, n.textContent); });
    doc.querySelectorAll("[style]").forEach(function (n) { n.setAttribute("style", css(path, n.getAttribute("style"))); });
    doc.querySelectorAll("a[href],area[href]").forEach(function (n) { if (OUTSIDE.test(n.getAttribute("href").trim())) newTab(n); });
    if (dir(path) && !doc.querySelector("base")) {
      const b = doc.createElement("base");
      b.setAttribute("href", "/_/" + dir(path));
      doc.head.insertBefore(b, doc.head.firstChild);
    }
    return "<!doctype html>" + doc.documentElement.outerHTML;
  }
  function render(path, hash) {
    const html = rewrite(path);
    document.open(); // also drops every listener of the page before
    document.write(html);
    document.close();
    window.addEventListener("click", function (e) {
      prepare(path, e);
      // page code that stops the click keeps it from the listener below: look right after that code, still before
      // the browser follows the link
      ["stopPropagation", "stopImmediatePropagation"].forEach(function (k) {
        const stop = e[k];
        e[k] = function () {
          stop.call(e);
          Promise.resolve().then(function () { follow(path, e); });
        };
      });
    }, true);
    window.addEventListener("click", function (e) { follow(path, e); });
    if (!hash && !location.hash) return;
    if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", function () { jump(hash); });
    else jump(hash);
  }

  // The files come once, from the parent window (and on the frame's own address from the file page's origin); the
  // listener is gone before the page's own code runs, so nothing the page sends later is taken as files.
  window.addEventListener("message", function onFiles(e) {
    if (done || e.source !== window.parent || (PARENT && e.origin !== PARENT)) return;
    if (!e.data || !Array.isArray(e.data.files)) return;
    done = true;
    window.removeEventListener("message", onFiles);
    e.data.files.forEach(function (f) {
      if (f && typeof f.path === "string" && f.bytes instanceof Uint8Array) files[f.path] = f;
    });
    if (e.data.entry in files) render(e.data.entry);
  });
  window.parent.postMessage({ orchFrame: "ready" }, PARENT || "*");
})();
