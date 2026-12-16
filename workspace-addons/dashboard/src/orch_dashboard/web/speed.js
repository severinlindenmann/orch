// Connection speed in the top bar (ORCH-3592; the owner picked draft A on ORCH-3572). A Debug switch in Settings >
// About & updates turns it on for this browser only (localStorage). On: a chip next to "Test version" shows a dot
// (green, yellow, red), the delay to this workspace and the data per second (a phone: dot and delay); a click opens
// the details. Off: nothing is measured, nothing is sent, the chip is gone.
// How it measures (outside critique, ORCH-3572):
// - Delay: a tiny GET /api/ping every 5 s, only while the page is in front. The server says in Server-Timing how long
//   it worked on it, so the delay splits into "on the way" (network, proxy, waiting in the browser) and "workspace".
// - Received and the last page load: the browser's own timing list, read with a PerformanceObserver (the default
//   buffer holds 250 entries; 120 script files and the polls fill it). A file the browser only checked again
//   (304) costs a whole trip, so it is counted; transferSize is 0 for a cached file.
// - Sent: the browser lists no request sizes, so the page's own fetch is wrapped here and counts each request.
(function (root) {
  "use strict";
  var KEY = "orch_speed_chip", PING = "/api/ping";
  var EVERY = 5000, WAIT = 10000, KEEP = 30, RATE_MS = 10000, SLOW_MS = 60000;
  var DELAY = [150, 500], LOAD = [5, 10];  // green under 150 ms, yellow to 500 ms; a page load over 5 s yellow, 10 s red
  var TONES = ["ok", "slow", "bad"];

  // ---- the pure part (tests load it in node) ----
  function level(ms, noAnswer, loadS) {
    var a = noAnswer ? 2 : ms == null ? 0 : ms > DELAY[1] ? 2 : ms > DELAY[0] ? 1 : 0;
    var b = loadS == null ? 0 : loadS > LOAD[1] ? 2 : loadS > LOAD[0] ? 1 : 0;
    return { tone: TONES[Math.max(a, b)], delay: a, load: b };
  }
  function fmtMs(ms) {
    if (ms == null) return "no answer";
    return ms >= 1000 ? (ms / 1000).toFixed(1) + " s" : Math.round(ms) + " ms";
  }
  function fmtBytes(b) {
    b = Math.max(0, b || 0);
    if (b < 1000) return Math.round(b) + " B";
    if (b < 1e6) return (b < 1e4 ? (b / 1e3).toFixed(1) : Math.round(b / 1e3)) + " KB";
    return (b / 1e6).toFixed(1) + " MB";
  }
  function fmtRate(bps) { return fmtBytes(bps) + "/s"; }
  // Server-Timing "app;dur=1.2": the workspace's own time in ms (null: the header is missing)
  function serverMs(header) {
    if (!header) return null;
    var m = /(?:^|,)\s*app;dur=([0-9.]+)/.exec(String(header));  // only ours: a proxy may add its own entries
    return m ? parseFloat(m[1]) : null;
  }
  function utf8(s) {
    s = String(s);
    if (typeof TextEncoder !== "undefined") return new TextEncoder().encode(s).length;
    return unescape(encodeURIComponent(s)).length;
  }
  // The bytes a request body takes (what the browser cannot tell): text, files, binary, forms
  function bodySize(body) {
    if (body == null) return 0;
    if (typeof body === "string") return utf8(body);
    if (typeof Blob !== "undefined" && body instanceof Blob) return body.size;
    if (typeof ArrayBuffer !== "undefined" && (body instanceof ArrayBuffer || ArrayBuffer.isView(body))) return body.byteLength;
    if (typeof URLSearchParams !== "undefined" && body instanceof URLSearchParams) return utf8(body.toString());
    if (typeof FormData !== "undefined" && body instanceof FormData) {
      var n = 0;
      body.forEach(function (v, k) { n += utf8(k) + (typeof v === "string" ? utf8(v) : (v && v.size) || 0); });
      return n;
    }
    return 0;
  }
  // One resource timing entry: bytes on the wire, and whether the browser only checked it again (a 304 is a whole
  // trip for a few hundred bytes) or took it from its cache (0 bytes, no trip)
  function entryKind(e) {
    var t = e.transferSize || 0, enc = e.encodedBodySize || 0;
    var again = e.responseStatus === 304 || (t > 0 && enc > 0 && t < enc);
    return { bytes: t, again: again, cached: t === 0 && enc > 0 };
  }
  // The last page load: seconds, its files and how many of them were only checked again
  function pageLoad(nav, entries) {
    if (!nav) return null;
    var end = nav.loadEventEnd || 0;
    if (!(end > 0)) return null;
    var files = 0, again = 0;
    (entries || []).forEach(function (e) {
      if (e.startTime > end) return;
      files++;
      if (entryKind(e).again) again++;
    });
    return { seconds: (end - (nav.startTime || 0)) / 1000, files: files, again: again };
  }
  // Plain words for where the workspace is: never the address itself
  function connectionKind(host) {
    host = String(host || "").toLowerCase().replace(/^\[|\]$/g, "");
    if (host === "localhost" || host === "::1" || /^127\./.test(host) || /\.localhost$/.test(host)) return "This computer";
    var m = /^(\d+)\.(\d+)\.\d+\.\d+$/.exec(host);
    if (m) {
      var a = +m[1], b = +m[2];
      if (a === 10 || (a === 192 && b === 168) || (a === 172 && b >= 16 && b <= 31) || (a === 100 && b >= 64 && b <= 127) || (a === 169 && b === 254)) return "Private network";
      return "Network";
    }
    if (/^f[cd][0-9a-f]{2}:/.test(host) || /\.(internal|local|lan|home\.arpa)$/.test(host)) return "Private network";
    return "Network";
  }
  function title(s) {
    var t = level(s.ms, s.noAnswer, s.load && s.load.seconds).tone;
    return t === "ok" ? "Fast" : t === "slow" ? "Slow" : s.noAnswer ? "No answer" : "Very slow";
  }
  // One plain sentence why
  function lead(s) {
    if (s.noAnswer) return "The workspace has not answered for 10 seconds.";
    var lv = level(s.ms, false, s.load && s.load.seconds);
    if (s.ms == null && !lv.load) return "Measuring the first answer…";
    if (lv.tone === "ok") return "Pages should feel quick.";
    if (lv.load >= lv.delay) {
      if (s.load.files && s.load.again * 2 > s.load.files) return "Most of the wait is the page checking its files again, one trip each.";
      return "The last page took long to load.";
    }
    if (s.server != null && s.server * 2 > s.ms) return "The workspace takes a while to answer.";
    return "Each answer takes a while to arrive.";
  }
  function splitWords(s) {
    if (s.ms == null || s.server == null) return "";
    var srv = Math.min(s.ms, s.server);
    return "on the way " + fmtMs(s.ms - srv) + " · workspace " + fmtMs(srv);
  }
  function report(s, now, ua) {
    var lines = [
      "orch connection speed, " + new Date(now).toISOString(),
      "State: " + title(s),
      "Delay: " + (s.noAnswer ? "no answer for 10 s" : s.ms == null ? "not measured yet" : fmtMs(s.ms) + (splitWords(s) ? " (" + splitWords(s) + ")" : "")),
      "Last page load: " + (s.load ? s.load.seconds.toFixed(1) + " s, " + s.load.files + " files, " + s.load.again + " checked again" : "not finished"),
      "Data since opened: " + fmtBytes(s.received) + " received, " + fmtBytes(s.sent) + " sent",
      "Now: " + fmtRate(s.rateIn) + " received, " + fmtRate(s.rateOut) + " sent",
      "Connection: " + s.connection,
      "Files and answers: " + s.requests,
      "Slowest answer, last minute: " + (s.slowest ? s.slowest.name + " " + fmtMs(s.slowest.ms) : "none"),
      "Delay, last " + s.history.length + " pings (ms): " + s.history.map(function (v) { return v == null ? "-" : Math.round(v); }).join(", ")
    ];
    if (ua) lines.push("Browser: " + ua);
    return lines.join("\n");
  }
  function sparkPoints(hist) {
    var max = 50;
    hist.forEach(function (v) { if (v != null && v > max) max = v; });
    var step = hist.length > 1 ? 60 / (hist.length - 1) : 0;
    return hist.map(function (v, i) { var y = v == null ? 0 : 19 - (v / max) * 18; return (i * step).toFixed(1) + "," + y.toFixed(1); }).join(" ");
  }
  function pathOf(name) {
    try { var u = new URL(name, "http://x/"); return u.pathname; } catch (e) { return String(name).split("?")[0]; }
  }

  var core = { KEY: KEY, PING: PING, EVERY: EVERY, WAIT: WAIT, level: level, fmtMs: fmtMs, fmtBytes: fmtBytes, fmtRate: fmtRate,
    serverMs: serverMs, bodySize: bodySize, entryKind: entryKind, pageLoad: pageLoad, connectionKind: connectionKind,
    title: title, lead: lead, splitWords: splitWords, report: report, sparkPoints: sparkPoints, pathOf: pathOf };
  if (typeof module !== "undefined" && module.exports) module.exports = core;
  if (!root || !root.document) return;

  // ---- the live part ----
  var doc = root.document, perf = root.performance;
  var on = false, gen = 0, startedAt = 0, giveUp = null, timer = null, observer = null, inFlight = null, seenEntries = [], events = [], chip = null, f = {};
  var s = fresh();
  function fresh() {
    return { ms: null, server: null, noAnswer: false, load: null, received: 0, sent: 0, rateIn: 0, rateOut: 0, requests: 0,
      slowest: null, history: [], connection: connectionKind(root.location && root.location.hostname) };
  }
  function stored() { try { return root.localStorage.getItem(KEY) === "1"; } catch (e) { return false; } }
  function now() { return perf && perf.now ? perf.now() : Date.now(); }

  // The page's own fetch, wrapped once: while on, every request's size counts as sent; off, it only passes through
  var inner = root.fetch;
  if (typeof inner === "function") {
    root.fetch = function (input, init) {
      if (on) {
        var url = (typeof Request !== "undefined" && input instanceof Request) ? input.url : String(input);
        count("out", utf8(url) + bodySize(init && init.body));
      }
      return inner.apply(this, arguments);
    };
  }
  function count(way, bytes) {
    if (!on) return;
    if (way === "out") s.sent += bytes; else s.received += bytes;
    events.push({ t: now(), way: way, bytes: bytes });
  }
  function rates() {
    var t = now(), from = t - RATE_MS, i = 0, a = 0, b = 0, span = Math.max(1, Math.min(RATE_MS, t - startedAt)) / 1000;
    while (i < events.length && events[i].t < from) i++;
    if (i) events.splice(0, i);
    events.forEach(function (e) { if (e.way === "in") a += e.bytes; else b += e.bytes; });
    s.rateIn = a / span; s.rateOut = b / span;
  }
  function took(list) {
    list.forEach(function (e) {
      seenEntries.push(e);
      s.requests++;
      var k = entryKind(e);
      s.received += k.bytes;
      if (k.bytes) events.push({ t: e.responseEnd || now(), way: "in", bytes: k.bytes });
    });
    if (seenEntries.length > 2000) seenEntries.splice(0, seenEntries.length - 2000);
  }
  function slowest() {
    var from = now() - SLOW_MS, best = null;
    seenEntries.forEach(function (e) {
      if ((e.responseEnd || 0) < from) return;
      if (!best || e.duration > best.ms) best = { name: pathOf(e.name), ms: e.duration };
    });
    s.slowest = best;
  }
  function readLoad() {
    var nav = perf && perf.getEntriesByType ? perf.getEntriesByType("navigation")[0] : null;
    s.load = pageLoad(nav, seenEntries);
  }
  function ping() {
    clearTimeout(timer); timer = null;
    if (!on || doc.visibilityState === "hidden") return;
    var ctl = typeof AbortController !== "undefined" ? new AbortController() : null;
    var t0 = now(), done = false, mine = gen;  // a ping of an earlier switch-on never counts (off and on within 10 s)
    var give = giveUp = setTimeout(function () { if (ctl) ctl.abort(); fail(); }, WAIT);
    inFlight = ctl;
    function fail() { if (done || !on || mine !== gen) return; done = true; clearTimeout(give); s.noAnswer = true; s.ms = null; s.server = null; keep(null); next(); }
    count("out", utf8(PING));
    inner.call(root, PING, { cache: "no-store", signal: ctl ? ctl.signal : undefined }).then(function (r) {
      if (done || mine !== gen) return;
      var ms = now() - t0;
      done = true; clearTimeout(give);
      if (!r || !r.ok) { done = false; fail(); return; }  // an old dashboard without the ping counts as no answer
      s.noAnswer = false; s.ms = ms; s.server = serverMs(r.headers && r.headers.get && r.headers.get("Server-Timing"));
      keep(ms); next();
    }, fail);
  }
  function keep(ms) { s.history.push(ms); if (s.history.length > KEEP) s.history.shift(); }
  function next() {
    inFlight = null;
    if (!on) return;
    readLoad(); rates(); slowest(); paint();
    if (doc.visibilityState !== "hidden") timer = setTimeout(ping, EVERY);
  }
  function onVisible() {
    if (!on) return;
    if (doc.visibilityState === "hidden") { clearTimeout(timer); timer = null; }
    else if (!timer && !inFlight) ping();
  }

  function start() {
    if (on) return;
    on = true; gen++; startedAt = now(); s = fresh(); events = []; seenEntries = [];
    try { if (perf.setResourceTimingBufferSize) perf.setResourceTimingBufferSize(1000); } catch (e) { /* older browser */ }
    if (typeof PerformanceObserver !== "undefined") {
      try {
        observer = new PerformanceObserver(function (list) { took(list.getEntries()); });
        observer.observe({ type: "resource", buffered: true });
      } catch (e) { observer = null; }
    }
    if (!observer && perf && perf.getEntriesByType) took(perf.getEntriesByType("resource"));
    doc.addEventListener("visibilitychange", onVisible);
    readLoad(); mount(); paint(); ping();
  }
  function stop() {
    on = false; gen++;
    clearTimeout(timer); timer = null; clearTimeout(giveUp); giveUp = null;
    try { if (perf.setResourceTimingBufferSize) perf.setResourceTimingBufferSize(250); } catch (e) { /* older browser */ }  // the browser's own size again
    if (inFlight) { try { inFlight.abort(); } catch (e) { /* gone */ } inFlight = null; }
    if (observer) { observer.disconnect(); observer = null; }
    doc.removeEventListener("visibilitychange", onVisible);
    events = []; seenEntries = []; s = fresh();
    if (chip) { chip.open = false; chip.hidden = true; }
  }
  function set(want) {
    try { if (want) root.localStorage.setItem(KEY, "1"); else root.localStorage.removeItem(KEY); } catch (e) { /* no storage */ }
    if (want) start(); else stop();
  }

  // ---- the chip and its details: built once, then only words change (no rebuild while it is open) ----
  function el(tag, cls, text) { var n = doc.createElement(tag); if (cls) n.className = cls; if (text != null) n.textContent = text; return n; }
  function row(dl, label, key) {
    dl.appendChild(el("dt", null, label));
    var dd = el("dd"); f[key] = el("span", "speed-v"); f[key + "Sub"] = el("span", "meta");
    dd.appendChild(f[key]); dd.appendChild(f[key + "Sub"]); dl.appendChild(dd);
  }
  function mount() {
    chip = doc.getElementById("speed-chip");
    if (!chip || (chip.dataset.built && chip.firstChild)) return;
    chip.dataset.built = "1";
    var sum = f.sum = el("summary", "chip outline");
    var name = el("span", "sr-only", "Connection speed: ");  // the chip's name holds its visible words
    f.dot = el("span", "dot"); f.dot.setAttribute("aria-hidden", "true");
    f.ms = el("span", "speed-num", "…"); f.rate = el("span", "speed-num speed-rate");
    f.word = el("span", "sr-only"); sum.appendChild(name); sum.appendChild(f.word); sum.appendChild(f.dot); sum.appendChild(f.ms); sum.appendChild(f.rate);
    var pop = el("div", "menu-pop speed-pop"); pop.setAttribute("role", "dialog"); pop.setAttribute("aria-label", "Connection speed");
    f.title = el("p", "menu-title"); f.lead = el("p", "speed-lead"); f.lead.setAttribute("role", "status");
    var dl = el("dl", "speed-kv");
    row(dl, "Delay", "delay"); row(dl, "Last page load", "load"); row(dl, "Data since opened", "data"); row(dl, "Connection", "way");
    var more = el("details", "speed-more"); more.appendChild(el("summary", null, "Details"));
    var wrap = el("div", "speed-spark");
    f.spark = doc.createElementNS("http://www.w3.org/2000/svg", "svg");
    f.spark.setAttribute("class", "spark"); f.spark.setAttribute("viewBox", "0 0 60 20"); f.spark.setAttribute("preserveAspectRatio", "none");
    f.spark.setAttribute("role", "img"); f.spark.setAttribute("aria-label", "Delay, last 2.5 minutes");
    f.line = doc.createElementNS("http://www.w3.org/2000/svg", "polyline"); f.spark.appendChild(f.line); wrap.appendChild(f.spark);
    var dl2 = el("dl", "speed-kv"); row(dl2, "Files and answers", "req"); row(dl2, "Slowest answer, last minute", "slow");
    more.appendChild(wrap); more.appendChild(dl2);
    var copy = el("button", "btn menu-item", "Copy for a problem report"); copy.type = "button"; copy.setAttribute("data-keep-open", "");
    copy.dataset.key = "speed-copy";
    copy.addEventListener("click", function () {
      var text = report(s, Date.now(), root.navigator && root.navigator.userAgent);
      var ok = function () { if (root.UI && root.UI.toast) root.UI.toast("Copied. Paste it into the problem report."); };
      try { root.navigator.clipboard.writeText(text).then(ok, function () {}); } catch (e) { /* no clipboard */ }
    });
    [f.title, f.lead, dl, more, copy].forEach(function (n) { pop.appendChild(n); });
    chip.replaceChildren(sum, pop);
    sum.setAttribute("aria-haspopup", "dialog");
    // Esc and a click outside close it (the page's menus close the same way)
    chip.addEventListener("keydown", function (e) {
      if (e.key !== "Escape" || !chip.open) return;
      e.preventDefault(); e.stopPropagation(); chip.open = false; sum.focus();
    });
    doc.addEventListener("pointerdown", function (e) { if (chip.open && !chip.contains(e.target)) chip.open = false; }, true);
  }
  function paint() {
    if (!chip) mount();
    if (!chip) return;
    chip.hidden = !on;
    if (!on) return;
    var lv = level(s.ms, s.noAnswer, s.load && s.load.seconds);
    chip.dataset.tone = lv.tone;
    f.dot.className = "dot " + (lv.tone === "ok" ? "ok" : lv.tone === "slow" ? "warn" : "bad");
    f.ms.textContent = s.noAnswer ? "No answer" : s.ms == null ? "…" : fmtMs(s.ms);
    f.rate.textContent = "· " + fmtRate(s.rateIn + s.rateOut);
    f.word.textContent = title(s) + ", ";
    f.title.textContent = title(s);
    f.lead.textContent = lead(s);
    f.delay.textContent = s.noAnswer ? "No answer" : s.ms == null ? "Measuring…" : fmtMs(s.ms);
    f.delaySub.textContent = splitWords(s);
    f.load.textContent = s.load ? s.load.seconds.toFixed(1) + " s" : "Still loading";
    f.loadSub.textContent = s.load ? s.load.files + " files, " + s.load.again + " checked again" : "";
    f.data.textContent = fmtBytes(s.received) + " received";
    f.dataSub.textContent = fmtBytes(s.sent) + " sent · now " + fmtRate(s.rateIn + s.rateOut);
    f.way.textContent = s.connection; f.waySub.textContent = "";
    f.req.textContent = String(s.requests); f.reqSub.textContent = "";
    f.slow.textContent = s.slowest ? fmtMs(s.slowest.ms) : "None";
    f.slowSub.textContent = s.slowest ? s.slowest.name : "";
    f.line.setAttribute("points", sparkPoints(s.history));
    f.spark.setAttribute("data-tone", lv.tone === "ok" ? "2" : lv.tone === "slow" ? "4" : "7");
  }

  root.OrchSpeed = Object.assign({ on: function () { return on; }, set: set, state: function () { return s; } }, core);
  function boot() { if (stored()) start(); }
  // the switch is kept per browser: another tab of it turning it on or off counts here too
  root.addEventListener && root.addEventListener("storage", function (e) { if (e.key === KEY || e.key === null) { if (stored()) start(); else stop(); } });
  if (doc.readyState === "loading") doc.addEventListener("DOMContentLoaded", boot); else boot();
})(typeof window !== "undefined" ? window : null);
