/* fernscout-mini: the page's only way to the server (docs/api.md). Every path is relative, so the site also runs
   under a prefix such as /a/travel/. The session lives in the HttpOnly cookie mini_session; the page never sees it. */
(function () {
  const A = (window.Api = {});

  class ApiError extends Error {
    constructor(status, msg) { super(msg || 'HTTP ' + status); this.status = status; }
  }
  A.Error = ApiError;

  async function req(path, { method = 'GET', body, headers = {}, okEmpty = false } = {}) {
    const h = { Accept: 'application/json', ...headers };
    if (body !== undefined) h['Content-Type'] = 'application/json';
    let r;
    try {
      r = await fetch(path, { method, headers: h, credentials: 'same-origin', body: body === undefined ? undefined : JSON.stringify(body) });
    } catch (e) { throw new ApiError(0, 'offline'); }
    if (r.status === 304 || (okEmpty && r.status === 204)) return null;
    let data = null;
    try { data = await r.json(); } catch (e) { /* not JSON */ }
    if (!r.ok) throw new ApiError(r.status, data && data.error);
    A.preview = A.preview || r.headers.get('X-Mini-Preview') === '1';
    return data;
  }
  const opt = p => p.catch(e => { if (e.status === 404 || e.status === 403) return null; throw e; });

  /* ---------- content ---------- */
  const cache = {};
  const ver = {};               // media src -> v, filled from the trip JSON (immutable caching on the server)
  A.index = () => cache.idx || (cache.idx = req('api/index.json'));
  A.trip = id => cache['t:' + id] || (cache['t:' + id] = req('api/trips/' + encodeURIComponent(id) + '.json').then(t => {
    for (const e of t.entries || []) for (const m of e.media || []) if (m.v) ver[m.src] = m.v;
    return t;
  }));
  /* not in docs/api.md yet: the 2027 plan, its open places, the traveller figures. Missing -> null and the page hides them. */
  A.plan = () => cache.plan || (cache.plan = opt(req('api/plan.json')));
  A.forget = () => { for (const k of Object.keys(cache)) delete cache[k]; };

  /* photos: the server makes 640, 1280 and 2000 px copies; ask for the smallest one that is big enough */
  A.media = (src, w) => {
    if (!src) return '';
    const size = !w ? 2000 : w <= 640 ? 640 : w <= 1280 ? 1280 : 2000;
    const v = ver[src];
    return `${src}?w=${size}${v ? '&v=' + encodeURIComponent(v) : ''}`;
  };
  A.video = src => { const v = ver[src]; return v ? `${src}?v=${encodeURIComponent(v)}` : src; };

  /* ---------- sign-in by e-mail ---------- */
  A.me = () => req('api/me');
  A.start = (name, email, lang) => req('api/auth/start', { method: 'POST', body: { name, email, lang } });
  A.verify = (email, code) => req('api/auth/verify', { method: 'POST', body: { email, code } });
  A.link = token => req('api/auth/link', { method: 'POST', body: { token } });
  A.signout = () => req('api/auth/signout', { method: 'POST', body: {} });

  /* ---------- comments and hearts (reader) ---------- */
  A.comments = (trip, day) => req('api/comments?trip=' + encodeURIComponent(trip) + (day ? '&day=' + encodeURIComponent(day) : ''));
  A.comment = (trip, day, text) => req('api/comments', { method: 'POST', body: { trip, day, text } });
  A.uncomment = id => req('api/comments/' + encodeURIComponent(id), { method: 'DELETE' });
  A.reactions = trip => req('api/reactions?trip=' + encodeURIComponent(trip));
  A.react = (trip, day) => req('api/react', { method: 'POST', body: { trip, day, kind: 'heart' } });

  /* ---------- where we are (delayed, coarse) ---------- */
  A.now = () => opt(req('api/now'));

  /* ---------- mini preview only (cli/README.md): never answers on the hosted site ---------- */
  const PH = { 'X-Mini-Preview': '1' };
  /* mini preview answers only on this computer; anywhere else there is nothing to ask */
  const local = /^(localhost|127\.0\.0\.1|\[::1\])$/.test(location.hostname);
  A.previewState = () => local ? opt(req('api/preview')) : Promise.resolve(null);
  A.previewAs = as => req('api/preview/as', { method: 'POST', body: { as }, headers: PH });
  A.changes = lang => req('api/preview/changes?lang=' + encodeURIComponent(lang || 'de'));
  A.sync = (lang, yes) => req('api/preview/sync?lang=' + encodeURIComponent(lang || 'de') + (yes ? '&yes=1' : ''), { method: 'POST', body: {}, headers: PH });
  A.syncState = () => req('api/preview/sync');
})();
