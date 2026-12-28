// The frame side of an add-on page orch ships, shown inside the dashboard (ORCH-186). The page runs sandboxed (an
// opaque origin): it can never read the dashboard's page secret or reach into the dashboard page. The dashboard
// hands it a pass for this add-on in the address fragment (#orch-frame=<pass>[&<the page's own hash>]); this
// script takes it out of the address at once and sends it as X-Orch-Frame on every call to this server.
// Load it FIRST (before any other script reads location.hash or calls fetch). Opened on its own (not framed, or
// not sandboxed) it does nothing.
(function () {
  var framed = false;
  try { framed = window.top !== window; } catch (e) { framed = true; }
  var off = {on: false, chan: null, url: function (u) { return u; }, EventSource: window.EventSource};
  // Touch sizes follow the window, never the frame (W-001, W-006): beside the Focus panel a framed page is narrower
  // than a phone while the window is a wide one with a mouse. The dashboard says which it is ({type:'orch.window',
  // wide}); the kit's 44 px touch rules stand down for html[data-window=wide]. Asked once at the start, told again
  // when the window changes. Only the parent's word counts, and it only sets these marks.
  // ORCH-6586: owner false: this person may look, not change. html[data-not-owner] hides what is marked
  // [data-owner-act] and shows the page's .owner-note; the page hears 'orch:owner' and draws again.
  if (framed) {
    window.addEventListener('message', function (e) {
      if (e.source !== window.parent || !e.data || e.data.type !== 'orch.window') return;
      if (e.data.wide === true) document.documentElement.setAttribute('data-window', 'wide');
      else document.documentElement.removeAttribute('data-window');
      var not = e.data.owner === false, root = document.documentElement;
      if (not === root.hasAttribute('data-not-owner')) return;
      if (not) root.setAttribute('data-not-owner', ''); else root.removeAttribute('data-not-owner');
      window.dispatchEvent(new Event('orch:owner'));
    });
    try { window.parent.postMessage({orch: 'frame-window'}, location.protocol + '//' + location.host); } catch (e) { /* opened on its own */ }
  }
  if (!framed || self.origin !== 'null') { window.OrchFrame = off; return; }

  var HEADER = 'X-Orch-Frame', PARAM = 'orch-frame';
  var here = location.protocol + '//' + location.host;  // the dashboard's origin (the frame's own is opaque)
  // #orch-frame=<pass>&orch-file=<file pass>&orch-chan=<message code>[&<the page's own hash>]
  var m = /^#orch-frame=([A-Za-z0-9_-]{20,64})&orch-file=([A-Za-z0-9_-]{20,64})&orch-chan=([0-9a-f]{32})(?:&(.*))?$/.exec(location.hash || '');
  var kept = null;
  try { kept = history.state && history.state.orchFrame; } catch (e) { kept = null; }  // this same page, reloaded
  // Only the message code is kept for a reload of this same page (history.state may be written to disk): the
  // passes stay in memory, a reload asks the dashboard for new ones.
  var pass = m ? m[1] : '', file = m ? m[2] : '', chan = m ? m[3] : (kept && /^[0-9a-f]{32}$/.test(kept.chan || '') ? kept.chan : null);
  if (m) {
    var state = {orchFrame: {chan: chan}};
    try { history.replaceState(state, '', location.pathname + location.search + (m[4] ? '#' + m[4] : '')); }
    catch (e) { location.replace('#' + (m[4] || '')); }
  }
  var own = location.pathname.split('/').slice(0, 3).join('/') + '/';  // /addon/<name>/: this add-on's places
  function same(u) {
    try { var x = new URL(u, location.href); return x.protocol + '//' + x.host === here; } catch (e) { return false; }
  }
  var ROOT_CALLS = ['/api/act', '/api/events', '/api/term', '/api/term/keys'];  // the server decides which add-on may
  function mine(u) {
    if (!same(u)) return false;
    var p = new URL(u, location.href).pathname;
    return p.indexOf(own) === 0 || ROOT_CALLS.indexOf(p) >= 0;
  }
  function tell(msg) {
    if (chan) msg.chan = chan;
    try { window.parent.postMessage(msg, here); } catch (e) { /* not in the dashboard */ }
  }
  // No pass (a reload inside the frame, an expired pass, a restarted dashboard): ask the dashboard to show this
  // place again with a fresh one. At most once every 5 seconds.
  var asked = 0;
  function renew() {
    var now = Date.now();
    if (now - asked < 5000) return;
    asked = now;
    tell({orch: 'frame-go', path: location.pathname, hash: (location.hash || '').slice(1), fresh: true});
  }
  if (!pass) renew();

  var realFetch = window.fetch;
  window.fetch = function (input, init) {
    var url = (typeof Request !== 'undefined' && input instanceof Request) ? input.url : String(input);
    if (pass && mine(url)) {  // only this add-on's own calls (and the dashboard calls a page makes); never redirected
      init = Object.assign({redirect: 'error'}, init || {});
      var h = new Headers(init.headers || (typeof input !== 'string' && input ? input.headers : undefined) || {});
      h.set(HEADER, pass);
      init.headers = h;
    }
    return realFetch.call(this, input, init).then(function (r) {
      if (r.status === 401 && mine(url)) renew();
      return r;
    });
  };

  // A picture, file or download address of this add-on: the read-only file pass rides along as a query value (an
  // <img> or a link cannot send a header). It never acts; the dashboard takes it off before the add-on sees it.
  function withPass(u) {
    if (!file || typeof u !== 'string' || !same(u)) return u;
    var x = new URL(u, location.href);
    if (x.pathname.indexOf(own) !== 0) return u;
    x.searchParams.set(PARAM, file);
    return u.charAt(0) === '/' && u.charAt(1) !== '/' ? x.pathname + x.search + x.hash : x.href;
  }

  // EventSource cannot send a header: the same stream read with fetch (only what the pages use: named events,
  // onopen, onerror, close).
  function FrameEvents(url) {
    var self_ = this, ctl = new AbortController(), handlers = {};
    this.onopen = null; this.onerror = null; this.onmessage = null;
    this.addEventListener = function (name, fn) { (handlers[name] = handlers[name] || []).push(fn); };
    this.close = function () { ctl.abort(); };
    function emit(name, data) {
      var ev = {type: name, data: data};
      (handlers[name] || []).forEach(function (fn) { try { fn(ev); } catch (e) { /* the page's own */ } });
      if (name === 'message' && self_.onmessage) self_.onmessage(ev);
    }
    window.fetch(url, {signal: ctl.signal, headers: {Accept: 'text/event-stream'}}).then(function (r) {
      if (!r.ok || !r.body) throw new Error('no stream');
      if (self_.onopen) self_.onopen({type: 'open'});
      var reader = r.body.getReader(), dec = new TextDecoder(), buf = '';
      function pump() {
        return reader.read().then(function (part) {
          if (part.done) throw new Error('closed');
          buf += dec.decode(part.value, {stream: true});
          var at;
          while ((at = buf.indexOf('\n\n')) >= 0) {
            var block = buf.slice(0, at); buf = buf.slice(at + 2);
            var name = 'message', data = [];
            block.split('\n').forEach(function (line) {
              if (line.indexOf('event:') === 0) name = line.slice(6).trim();
              else if (line.indexOf('data:') === 0) data.push(line.slice(5).replace(/^ /, ''));
            });
            if (data.length) emit(name, data.join('\n'));
          }
          return pump();
        });
      }
      return pump();
    }).catch(function () { if (!ctl.signal.aborted && self_.onerror) self_.onerror({type: 'error'}); });
  }

  // Links: a place of this add-on is opened by the dashboard (so the new page gets a pass), a link to the
  // dashboard's own page (target _top, "/#...") moves the dashboard. Nothing else leaves the frame on its own.
  document.addEventListener('click', function (e) {
    if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    var a = e.target && e.target.closest ? e.target.closest('a[href]') : null;
    if (!a || a.hasAttribute('download')) return;
    var target = (a.getAttribute('target') || '').toLowerCase(), u;
    try { u = new URL(a.getAttribute('href'), location.href); } catch (err) { return; }
    if (!same(u.href)) {  // another site opens in a new tab, never in this frame
      if (!target || target === '_self' || target === '_top' || target === '_parent') e.preventDefault();
      return;
    }
    if (target === '_top' || target === '_parent') {
      if (u.pathname === '/' && !u.search) { e.preventDefault(); tell({orch: 'frame-top', hash: u.hash.slice(1)}); }
      return;
    }
    if (target && target !== '_self') {  // a new tab: only this add-on's own files, never another page here
      if (u.pathname.indexOf(own) !== 0) e.preventDefault();
      return;
    }
    if (u.pathname === location.pathname && !u.search && u.hash) return;  // a place on this page: the browser scrolls
    e.preventDefault();
    if (u.pathname.indexOf(own) === 0 && !u.search) tell({orch: 'frame-go', path: u.pathname, hash: u.hash.slice(1)});
  });
  // A form never takes the frame to another page of this server (nothing here is sent by a form).
  // (The page's own submit handlers still run: only the browser's navigation is stopped.)
  document.addEventListener('submit', function (e) {
    var action = e.target && typeof e.target.action === 'string' ? e.target.action : location.href;
    if (same(action || location.href)) e.preventDefault();
  }, true);
  // A move inside this same page (its own #place, e.g. Factory's #/order/<id>) loads nothing, so the dashboard would
  // never hear of it: tell it where the page is now, so its address, reload and Back keep this place (ORCH-241).
  // Only with the message code (the dashboard drops a frame-at without it) and only a place it would accept.
  var at = location.hash;
  function moved() {
    if (!chan || location.hash === at) return;
    at = location.hash;
    var hash = at.slice(1);
    if (/^[A-Za-z0-9_\/-]{0,200}$/.test(hash)) tell({orch: 'frame-at', path: location.pathname, hash: hash});
  }
  window.addEventListener('hashchange', moved);
  window.addEventListener('popstate', moved);

  window.OrchFrame ={on: true, chan: chan, url: withPass, EventSource: FrameEvents};
})();
