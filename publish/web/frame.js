// /_/frame.html: runs inside <iframe sandbox="allow-scripts"> on the file page (opaque origin, so it cannot
// reach the parent page, its #k= key, cookies or storage). When the server has a frame address of its own
// (ORCH_PUBLISH_FRAME_URL, ORCH-4147) it runs there instead, inline, with allow-same-origin: another origin than the
// file page, so embedded video players get a real origin and the page still cannot reach the file page. The parent posts the decrypted files once:
// {entry, files: [{path, type, bytes}]}. Relative URLs in the page, its CSS and fetch()/XHR calls are
// served from those files via blob: URLs. Links to other .html files of the folder open them in place, its other files
// download, #links scroll, a file that is not there says so (ORCH-4822); links to other sites open in a new tab (a
// site loaded inside this frame is blocked by the file page's CSP; ORCH-4145). Scripts of the folder can import each
// other: see "Imports" below (ORCH-6611).
"use strict";
(function () {
  if (typeof module !== "undefined" && module.exports) { module.exports = { findImports }; return; } // node --test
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

  // Where a reference in the file `base` points to in the folder, or null (other site, data:). ".." stops at the top.
  function place(base, ref) {
    if (!ref || /^(?:[a-z][a-z0-9+.-]*:|\/\/|#)/i.test(ref)) return null;
    ref = ref.split("#")[0].split("?")[0];
    const out = [];
    (ref.charAt(0) === "/" ? ref.slice(1) : dir(base) + ref).split("/").forEach(function (s) {
      if (s === "..") out.pop();
      else if (s !== "." && s !== "") out.push(s);
    });
    try { return decodeURIComponent(out.join("/")); } catch (e) { return null; }
  }
  // The same, but only a file that is there.
  function resolve(base, ref) {
    const p = place(base, ref);
    return p !== null && p in files ? p : null;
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
      const body = ext(p) === "css" ? css(p, new TextDecoder().decode(f.bytes)) : isScript(p) ? scriptFile(p) : f.bytes;
      urls[p] = URL.createObjectURL(new Blob([body], { type: TYPES[ext(p)] || "application/octet-stream" }));
    }
    return urls[p];
  }

  // Imports (ORCH-6611). "./b.js" means nothing inside a blob: file, so an import of a file of the folder gets a name,
  // orch:/<page number>/<path>, and an import map in the page says which blob: each name is. With names, files may
  // import each other in a circle. Only the text of an import is changed, and only when it points to a file that is
  // there: everything else stays as written and is allowed or refused by the browser and the CSP as before. A name the
  // map does not know leads nowhere (no such protocol), so an import in a script file never asks the server for a name.
  const isScript = (p) => /^m?js$/.test(ext(p));
  const found = Object.create(null); // script file -> its imports
  let pageNo = 0; // the browser runs a module once per address: every page shown gets new ones
  let importing = false; // the page being written, or a script it loads, imports something
  const quoted = (s) => JSON.stringify(s).replace(/</g, "\\u003c");
  let pageMaps = []; // the page's own import maps
  let pagePath = ""; // what their addresses start from
  // The key of an import map that counts for `ref`: itself, else the longest "dir/" it starts with.
  function keyFor(imports, ref) {
    let best = null;
    Object.keys(imports || {}).forEach(function (k) {
      if (k === ref || (/\/$/.test(k) && ref.indexOf(k) === 0 && (best === null || k.length > best.length))) best = k;
    });
    return best;
  }
  // The file of the folder that the page's own import map means with `ref`, or null.
  function named(ref) {
    for (const m of pageMaps) {
      const k = keyFor(m.imports, ref);
      if (k === null) continue; // of two maps the first one counts
      const to = m.imports[k];
      return typeof to === "string" && (k === ref || /\/$/.test(to)) ? resolve(pagePath, to + ref.slice(k.length)) : null;
    }
    return null;
  }
  // What to import instead of `ref` in the file `base`. As in every browser only ./ ../ and / name a file; other names
  // are the import map's. They too get this page's own name: a map of the page before stays in the window.
  function importName(base, ref) {
    if (typeof ref !== "string") return ref;
    const p = /^\.{0,2}\//.test(ref) ? resolve(base, ref) : named(ref);
    if (!p) return ref;
    return isScript(p) ? "orch:/" + pageNo + "/" + p.split("/").map(encodeURIComponent).join("/") : url(p);
  }
  // import(...) is worked out when it runs: its text may be put together by the page.
  Object.defineProperty(window, "__orchImport", { value: importName });
  function script(base, text, imports) {
    if (imports.length) importing = true;
    let out = "";
    let at = 0;
    imports.forEach(function (i) {
      out += text.slice(at, i.from);
      at = i.to;
      // A function of the page may end up in a worker, where there is no __orchImport: there the text stays as it is.
      if (i.call) { out += i.call === "start" ? "(globalThis.__orchImport||((b,r)=>r))(" + quoted(base) + "," : ")"; return; }
      const ref = text.slice(i.from + 1, i.to - 1);
      const name = importName(base, ref);
      out += name === ref ? text.slice(i.from, i.to) : quoted(name);
    });
    return out + text.slice(at);
  }
  function scriptFile(p) {
    if (found[p] && !found[p].length) return files[p].bytes;
    const text = new TextDecoder().decode(files[p].bytes);
    if (!found[p]) found[p] = findImports(text);
    return found[p].length ? script(p, text, found[p]) : files[p].bytes;
  }
  // The page's own import map, with the files of the folder in it.
  function mapped(path, imports) {
    const out = Object.create(null);
    Object.keys(imports || {}).forEach(function (key) {
      const to = imports[key];
      const p = typeof to === "string" ? resolve(path, to) : null;
      out[key] = p ? url(p) : to;
      const folder = !p && typeof to === "string" && /\/$/.test(key) && /\/$/.test(to) ? place(path, to) : null;
      if (folder === null) return;
      Object.keys(files).forEach(function (f) { // "lib/": "./vendor/": a blob: has no folder, so file by file
        const start = folder && folder + "/";
        if (f.indexOf(start) !== 0) return;
        delete out[key];
        const name = key + f.slice(start.length);
        if (keyFor(imports, name) === key) out[name] = url(f); // a more exact key of the page counts
      });
    });
    return out;
  }
  const mapTags = (doc) => Array.from(doc.querySelectorAll('script[type="importmap" i]'));
  function readMaps(path, doc) {
    pagePath = path;
    pageMaps = [];
    mapTags(doc).forEach(function (n) {
      try { pageMaps.push(JSON.parse(n.textContent) || {}); } catch (e) { /* the browser refuses it too */ }
    });
  }
  function addImportMap(path, doc) {
    const own = mapTags(doc);
    if (!importing && !own.length) return;
    const map = { imports: Object.create(null), scopes: Object.create(null) };
    Object.keys(files).filter(isScript).forEach(function (p) { map.imports[importName("", "/" + p.split("/").map(encodeURIComponent).join("/"))] = url(p); });
    pageMaps.forEach(function (m) {
      map.imports = Object.assign(mapped(path, m.imports), map.imports); // of two maps the first one counts
      Object.keys(m.scopes || {}).forEach(function (s) { map.scopes[s] = Object.assign(mapped(path, m.scopes[s]), map.scopes[s]); });
    });
    const el = own.shift() || doc.head.insertBefore(doc.createElement("script"), doc.head.firstChild);
    own.forEach(function (n) { n.remove(); });
    el.setAttribute("type", "importmap");
    el.textContent = JSON.stringify(map).replace(/</g, "\\u003c");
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
    if (p) args[1] = isScript(p) ? URL.createObjectURL(new Blob([files[p].bytes], { type: TYPES.js })) : url(p); // as shared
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

  // Before the page's own click code: an outside link opens in a new tab with no handle on this frame.
  function prepare(path, e) {
    const a = link(e);
    const to = a && sort(path, a);
    if (to && to.kind === "outside") newTab(a);
  }
  // After the page's own click code (which sees the link as written), unless that handled the click. A file of the
  // folder downloads; a tab of its own would inherit this frame's sandbox, and Chrome shows no PDF in there.
  function follow(path, e) {
    const a = !e.defaultPrevented && link(e);
    const to = a && sort(path, a);
    if (!to || to.kind === "outside") return;
    if (to.kind === "file") { // the browser follows the link as it is now
      a.setAttribute("download", a.getAttribute("download") || to.path.slice(dir(to.path).length));
      a.setAttribute("href", URL.createObjectURL(new Blob([files[to.path].bytes], { type: TYPES[ext(to.path)] || "application/octet-stream" })));
      a.removeAttribute("target");
      return;
    }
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
        if (!p) return;
        n.setAttribute(a, url(p));
        n.removeAttribute("integrity"); // the check sum of the file before its references were changed
      });
    };
    pageNo++;
    importing = false;
    Object.keys(urls).filter(isScript).forEach(function (p) { URL.revokeObjectURL(urls[p]); delete urls[p]; });
    readMaps(path, doc); // before the first script is read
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
    doc.querySelectorAll("script:not([src])").forEach(function (n) {
      if (!/^(?:module|(?:text|application)\/(?:java|ecma)script)?$/i.test((n.getAttribute("type") || "").trim())) return;
      const imports = findImports(n.textContent);
      if (imports.length) n.textContent = script(path, n.textContent, imports);
    });
    addImportMap(path, doc);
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

  // Where a script imports: {from, to} is the quoted name of `import "x"` and `... from "x"`; with call: "start" or "end"
  // it is the place before and after what stands in import(...). Reads the text once, token by token, so the same words in strings, comments, templates and
  // regular expressions do not count.
  function findImports(text) {
    const out = [];
    if (!/\b(?:import|from)\b/.test(text)) return out;
    const REGEX_AFTER = /^(?:[^\w$.)\]"'`#]|return|typeof|instanceof|in|of|new|delete|void|throw|case|do|else|yield|await|default|extends)$/;
    const OBJECT_AFTER = /^(?:[(,=:[?&|!+~^%*-]|\.\.\.|return|typeof|in|of|new|void|throw|yield|await|default|extends)$/;
    const word = /[\w$\\\u0080-\u1fff\u200c\u200d\u2070-\ufefe\uff00-\uffff]+/y;
    const open = []; // what is open here: ( [ { or the ${ of a template
    const size = text.length;
    let last = ";"; // the token before; "a" for a name after a dot, ")" for anything a value can end with
    let i = 0;
    let noRegex = 0; // up to here a "/" was looked at as the start of a regular expression already
    const lineEnd = (at) => { const n = text.indexOf("\n", at); return n < 0 ? size : n; };
    function template() { // i is after ` or after the } of ${}
      for (; i < size; i++) {
        if (text[i] === "\\") i++;
        else if (text[i] === "`") { i++; last = ")"; return; }
        else if (text[i] === "$" && text[i + 1] === "{") { i += 2; open.push({ template: true }); last = "("; return; }
      }
    }
    function regexEnd() {
      let set = false;
      for (let n = i + 1; n < size && text[n] !== "\n"; n++) {
        if (text[n] === "\\") n++;
        else if (text[n] === "[") set = true;
        else if (text[n] === "]") set = false;
        else if (text[n] === "/" && !set) return n + 1;
      }
      return 0;
    }
    if (text.slice(0, 2) === "#!") i = lineEnd(0);
    while (i < size) {
      const c = text[i];
      const top = open[open.length - 1];
      word.lastIndex = i;
      const w = word.exec(text);
      if (w) {
        last = last === "." || last === "#" ? "a" : w[0];
        i = word.lastIndex;
      } else if (/\s/.test(c)) i++;
      else if (c === "/" && text[i + 1] === "/") i = lineEnd(i);
      else if (c === "/" && text[i + 1] === "*") {
        i = text.indexOf("*/", i + 2) + 2;
        if (i === 1) return out;
      } else if (c === '"' || c === "'") {
        const from = i++;
        while (i < size && text[i] !== c && text[i] !== "\n") i += text[i] !== "\\" ? 1 : text.substr(i + 1, 2) === "\r\n" ? 3 : 2;
        i++;
        if (last === "from" || last === "import") out.push({ from: from, to: i });
        last = ")";
      } else if (c === "`") { i++; template(); }
      else if (c === "/") {
        const end = i >= noRegex && REGEX_AFTER.test(last) ? regexEnd() : 0;
        if (!end && i >= noRegex && REGEX_AFTER.test(last)) noRegex = lineEnd(i); // the line is searched once
        last = end ? ")" : "/";
        i = end || i + 1;
      } else if (c === "(") {
        i++;
        open.push({ call: last === "import" ? i : 0, head: /^(?:if|while|for|with)$/.test(last) });
        last = "(";
      } else if (c === "{") {
        i++;
        open.push({ object: OBJECT_AFTER.test(last) });
        last = "{";
      } else if (c === "[") { i++; open.push({}); last = "["; }
      else if (c === ")" || c === "]" || c === "}") {
        i++;
        open.pop();
        if (c === "}" && top && top.template) { template(); continue; }
        // a method may be called import: import(x) { }
        if (c === ")" && top && top.call && !/^\s*\{/.test(text.slice(i, i + 200))) {
          const end = top.comma || i - 1;
          out.push({ from: top.call, to: top.call, call: "start" }, { from: end, to: end, call: "end" });
        }
        last = c === "}" && top && !top.object || c === ")" && top && top.head ? ";" : ")";
      } else {
        if (c === "," && top && top.call && !top.comma) top.comma = i;
        const three = text.substr(i, 3) === "...";
        const twice = (c === "+" || c === "-") && text[i + 1] === c;
        last = three ? "..." : twice ? ")" : c;
        i += three ? 3 : twice ? 2 : 1;
      }
    }
    return out.sort((a, b) => a.from - b.from);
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
