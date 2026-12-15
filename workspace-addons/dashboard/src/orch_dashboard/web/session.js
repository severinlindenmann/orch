// Starts the page session (H1/H2): a one-time sign-in link (`orch login`, the orch menu, or a link made in Settings > Sign-in for
// another computer) opens this page with a token in the URL fragment. The fragment is never sent in a request; it is
// posted once and removed from the address bar. The answer carries the page secret: it is kept in localStorage (per
// origin, so a page on another port or host never sees it; every tab of this browser shares it, so a second window
// works too) and sent as X-Orch-Page on every same-origin request. The session cookie alone is never enough (browsers
// send it to every port of the host). The page keeps loading meanwhile, with no stop and no reload (ORCH-1670): every
// request waits for the sign-in, and app.js starts its data after it (window.orchSignIn). The sign-in is the ONLY
// check: where the browser is (this computer, another one, behind a proxy) does not matter.
(function () {
  var KEY = "orch_page_secret", HEADER = "X-Orch-Page", COMMAND = "orch login";
  function stored() {
    var v = "";
    try { v = localStorage.getItem(KEY) || ""; } catch (e) { v = ""; }
    if (v) return v;
    try {  // a tab signed in before the secret moved to localStorage: keep it, and share it with the other tabs
      v = sessionStorage.getItem(KEY) || "";
      if (v) localStorage.setItem(KEY, v);
    } catch (e) { /* no storage */ }
    return v;
  }
  var realFetch = window.fetch, pendingSignIn = null;  // pendingSignIn: the sign-in of this load while it runs
  window.fetch = function (input, init) {
    var self = this;
    if (pendingSignIn) return pendingSignIn.then(function () { return send(self, input, init); });
    return send(self, input, init);
  };
  function send(self, input, init) {
    var secret = stored();
    if (secret) {
      var url = (typeof Request !== "undefined" && input instanceof Request) ? input.url : String(input);
      var local = false;
      try { local = new URL(url, location.href).origin === location.origin; } catch (e) { local = false; }
      if (local) {
        init = Object.assign({}, init || {});
        var h = new Headers(init.headers || (typeof input !== "string" && input ? input.headers : undefined) || {});
        h.set(HEADER, secret);
        init.headers = h;
      }
    }
    return realFetch.call(self, input, init).then(function (r) {
      if (r.status === 401 || r.status === 403) signInNotice(r);
      return r;
    });
  }
  // The server does not know this browser's session (never signed in here, or the sign-in ended): say so once, in
  // plain words. Nothing restarted: this is never an update notice (those come from update.js after a real update).
  function signInNotice(r) {
    r.clone().text().then(function (t) {
      var login = window.orchLogin;  // login.js: the sign-in screen
      if (t.indexOf("Sign in to ") === 0) {
        if (login && login.available()) login.showLogin(); else showSignIn(t);
      }
    }).catch(function () {});
  }
  function showSignIn(t) {
    {
      if (document.getElementById("orch-signin")) return;
      // never under an open dialog (a modal sits above the page): close it so the notice can be read
      Array.prototype.forEach.call(document.querySelectorAll("dialog[open]"), function (d) { try { d.close(); } catch (e) { /* gone */ } });
      var b = document.createElement("div");
      b.id = "orch-signin"; b.className = "banner info orch-notice"; b.setAttribute("role", "alert");
      b.style.cssText = "margin:8px 16px 0";
      var d = document.createElement("div"); d.textContent = t; b.appendChild(d);
      if (t.indexOf(COMMAND) !== -1) {  // the notice names the sign-in command: one click copies it
        var c = document.createElement("button"); c.type = "button"; c.className = "btn primary sm"; c.textContent = "Copy command";
        c.style.marginTop = "8px"; c.style.marginRight = "8px";
        c.onclick = function () {
          var done = function () { c.textContent = "Copied"; };
          try { navigator.clipboard.writeText(COMMAND).then(done, function () { c.textContent = COMMAND; }); }
          catch (e) { c.textContent = COMMAND; }  // no clipboard here: show the words to type
        };
        b.appendChild(c);
      }
      var x = document.createElement("button"); x.type = "button"; x.className = "btn sm"; x.textContent = "Got it"; x.style.marginTop = "8px";
      x.onclick = function () { b.remove(); };
      b.appendChild(x);
      (document.body || document.documentElement).insertBefore(b, (document.body || document.documentElement).firstChild);
    }
  }
  // A sign-in link pasted into a tab that is already open only changes the hash: no load happens, so the router would
  // show "Page not found" for it. Treat it like a fresh load: this listener is added before the app's (session.js
  // loads first), takes the token out of the address and stops the event, so the app never routes to it (#1918).
  window.addEventListener("hashchange", function (e) {
    if (!spend(false)) return;
    if (e && e.stopImmediatePropagation) e.stopImmediatePropagation();
  });
  // Back from Sign in with the relay (ORCH-3033): the server left a one-time code in a short cookie, never the page
  // key itself (ORCH-3724: browsers send a host's cookies to every port of it). The cookie is dropped at once and the
  // code traded (with the verifier login.js kept in this origin's storage) for this page's key, which goes into this
  // page's storage; every other request of this load waits
  // for it (pendingSignIn), so the first ones (the sign-in chip's state too) already carry the key.
  (function relayKey() {
    var m = /(?:^|;\s*)orch_relay_code=([A-Za-z0-9_-]{20,100})/.exec(document.cookie || "");
    if (!m) return;
    document.cookie = "orch_relay_code=; Path=/; Max-Age=0; SameSite=Strict" + (location.protocol === "https:" ? "; Secure" : "");
    var verifier = "";  // login.js kept it in this origin's storage at the start: another port never has it
    try { verifier = localStorage.getItem("orch_relay_verifier") || ""; localStorage.removeItem("orch_relay_verifier"); } catch (e) { verifier = ""; }
    var done = realFetch("/signin/relay/key", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ code: m[1], verifier: verifier }),
    }).then(function (r) {
      if (!r.ok) return;  // a spent or ended code: the page shows the sign-in screen (the cookie alone never acts)
      return r.json().then(function (j) {
        if (!j || typeof j.secret !== "string" || !j.secret) return;  // never put an empty key over a good one
        try { localStorage.setItem(KEY, j.secret); sessionStorage.removeItem(KEY); } catch (e) { /* no storage: watch-only */ }
      });
    }).catch(function () { /* offline: the page shows the sign-in screen */ });
    pendingSignIn = done.then(function () { pendingSignIn = null; });
    window.orchSignIn = pendingSignIn;
  })();
  spend(true);
  // A refused sign-in link: the sign-in screen says the link no longer works and how to get in (ask for a new
  // link), and the page goes on as a browser that is not signed in (ORCH-1851). Without the login
  // screen (or for a watch-only page) the notice keeps the server's words and nothing starts.
  function refused(t) {
    if (document.readyState === "loading") {  // login.js may not be there yet: answer once the page's scripts ran
      return new Promise(function (done) { document.addEventListener("DOMContentLoaded", function () { done(refused(t)); }); });
    }
    var login = window.orchLogin;
    if (login && login.available() && t.indexOf("watch-only") === -1) {
      var first = (/^[^.]*\./.exec(t) || ["This sign-in link did not work."])[0];
      login.showLogin(first + " Ask the person who sent it for a new one.");
      return undefined;
    }
    showSignIn(t);
    return new Promise(function () { /* a refused link: nothing starts, the words stay */ });
  }
  function spend(loading) {
    var m = /[#&]launch=([A-Za-z0-9_-]{20,64})/.exec(location.hash || "");
    if (!m) return false;
    // The app must NOT fetch (or read a one-time notice) before the session exists. While the page loads, its scripts
    // keep loading: every request waits for this sign-in (pendingSignIn) and app.js starts after it. Never window.stop() and
    // reload here: that aborted every script already on its way and loaded the page twice (ORCH-1670). A tab that was
    // already open (a pasted link) did start without the session, so it reloads once signed in.
    // the page address before the token stays (a live page address of one ticket, then #launch=...)
    history.replaceState(null, "", location.pathname + location.search + (location.hash || "").replace(/[#&]launch=[A-Za-z0-9_-]+$/, ""));
    var failed = "This sign-in link did not work. Sign in again: run orch login in your own terminal, or click Open dashboard in the orch menu.";
    // the page secret this browser already holds goes along: the server then knows it is this browser's own link
    // opened again and keeps the session instead of ending it (ORCH-3773)
    var head = { "Content-Type": "application/json" }, have = stored();
    if (have) head[HEADER] = have;
    var done = realFetch("/session", {
      method: "POST",
      headers: head,
      body: JSON.stringify({ token: m[1] }),
    }).then(function (r) {
      if (!r.ok) {  // a used or ended link: say so (the page would stay on empty boxes with no word why)
        return r.text().then(function (t) { return refused(t || failed); });
      }
      return r.json().then(function (j) {
        if (j && j.kept) {  // signed in already: keep the secret; only the sign-in page has no dashboard to show
          if (document.documentElement.hasAttribute("data-signin-only")) location.reload();
          return;
        }
        try { localStorage.setItem(KEY, j.secret || ""); } catch (e) { /* no storage: the page stays watch-only */ }
        try { sessionStorage.removeItem(KEY); } catch (e) { /* none */ }
        // the sign-in page (signin.html, ORCH-3438) has no dashboard to start: reload, the server now sends it
        if (!loading || document.documentElement.hasAttribute("data-signin-only")) location.reload();
      });
    }, function () { return refused(failed); });
    if (loading) {
      pendingSignIn = done.then(function () { pendingSignIn = null; });
      window.orchSignIn = pendingSignIn;
    }
    return true;
  }
})();
// ORCH-3569 (owner: Review slow over the private address): the first state read starts with this, the page's first
// script, side by side with the ~90 script files, not after the last of them (it waited 1.5 s for them on a cold load).
// It waits for a sign-in in progress (window.fetch above); app.js takes it once for its first read (orchFirstState).
// Not on a shared copy (its scripts are inline) nor on the sign-in page.
(function () {
  var me = document.currentScript;
  if (!me || !me.src || document.documentElement.hasAttribute("data-signin-only")) return;
  try {
    window.orchFirstState = window.fetch("/api/state", { cache: "no-store" });
    window.orchFirstState.catch(function () { /* app.js reads again */ });
  } catch (e) { window.orchFirstState = null; }
  // E2E r12 #25: on a ticket's page the whole ticket is read side by side with the state too (a finished ticket is
  // not in the state: the page asked for it only once the state was in, and the two waits added up, 4.4 s warm).
  // app.js takes it once (loadFullTicket) when it is the ticket it asks for, else it reads again.
  try {
    var m = /^#ticket\/([A-Za-z0-9_-]{1,40})(?:[/?]|$)/.exec(location.hash || "");
    window.orchFirstTicket = m ? window.fetch("/api/ticket/" + m[1], { cache: "no-store" })
      .then(function (r) { return r.ok ? r.json() : null; }).catch(function () { return null; }) : null;
  } catch (e) { window.orchFirstTicket = null; }
})();
// A page loaded while an add-on change reinstalls orch can get its scripts missing or empty (the old server still
// answers while the files are replaced) and then stays on the loading skeleton (ORCH-1034, seen in the walk). A
// script of this page that fails to load: reload once a few seconds later, when the restarted server serves them,
// at most every 20 s so a page that really lacks a file does not reload without end.
(function () {
  var KEY = "orch_reload_broken", armed = false;
  window.addEventListener("error", function (event) {
    var el = event && event.target;
    if (armed || !el || el.tagName !== "SCRIPT" || !el.src) return;
    try { if (new URL(el.src, location.href).origin !== location.origin) return; } catch (e) { return; }
    var last = 0;
    try { last = Number(sessionStorage.getItem(KEY)) || 0; } catch (e) { return; }  // no storage: never reload
    if (Date.now() - last < 20000) return;
    armed = true;
    try { sessionStorage.setItem(KEY, String(Date.now())); } catch (e) { return; }
    setTimeout(function () { location.reload(); }, 4000);
  }, true);
})();
