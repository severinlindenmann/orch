/* service worker: photos, map tiles and trip data come from a local cache after the first visit.
   - photos with a version (media/...?w=..&v=..), figures, map tiles: cache first, then network (they never change:
     the server sends them as immutable, v changes with the file)
   - the trip list, trips and the app's own files: network first with a 2.5 s limit, cache as fallback
   - sign-in, comments, hearts, position, preview and weather: network only, never cached here
   The page clears every cache when the reader signs out (guest-only photos and days must not stay behind).
   Caches are versioned so an update replaces them cleanly. */
const V = 'mini-1';
const IMG = V + '-img', TILE = V + '-tile', DATA = V + '-data';
const MAX = { [IMG]: 900, [TILE]: 1500 };

self.addEventListener('install', e => { self.skipWaiting(); });
self.addEventListener('activate', e => {
  e.waitUntil(caches.keys().then(ks => Promise.all(ks.filter(k => !k.startsWith(V)).map(k => caches.delete(k)))).then(() => self.clients.claim()));
});

const isImg = u => (/\/media\//.test(u.pathname) && u.searchParams.has('v') && u.searchParams.has('w')) || /\/figures\/.+\.svg$/.test(u.pathname);
const isData = u => /\/api\/(index\.json|trips\/|plan\.json)/.test(u.pathname);
const isApi = u => /\/api\//.test(u.pathname);
const isTile = u => /tile\.openstreetmap\.org|arcgisonline\.com/.test(u.hostname);
const isWeather = u => /open-meteo\.com/.test(u.hostname);

async function trim(name) {
  const c = await caches.open(name), ks = await c.keys(), max = MAX[name] || 0;
  if (max && ks.length > max) for (const k of ks.slice(0, ks.length - max)) await c.delete(k);
}
async function cacheFirst(req, name) {
  const c = await caches.open(name), hit = await c.match(req);
  if (hit) return hit;
  const res = await fetch(req);
  if (res.ok || res.type === 'opaque') { c.put(req, res.clone()); trim(name); }
  return res;
}
async function networkFirst(req) {
  const c = await caches.open(DATA);
  try {
    const res = await Promise.race([fetch(req), new Promise((_, rej) => setTimeout(() => rej(new Error('slow')), 2500))]);
    if (res.ok) c.put(req, res.clone());
    return res;
  } catch (e) { const hit = await c.match(req); if (hit) return hit; throw e; }
}

self.addEventListener('fetch', e => {
  const req = e.request; if (req.method !== 'GET') return;
  const u = new URL(req.url);
  if (isWeather(u)) return;
  if (isImg(u)) { e.respondWith(cacheFirst(req, IMG)); return; }
  if (isTile(u)) { e.respondWith(cacheFirst(req, TILE)); return; }
  if (u.origin !== location.origin) return;
  if (isData(u) || !isApi(u)) e.respondWith(networkFirst(req));
});

/* the page can ask to warm the cache: postMessage({ warm: [urls] }) */
self.addEventListener('message', e => {
  const urls = (e.data && e.data.warm) || []; if (!urls.length) return;
  e.waitUntil(caches.open(IMG).then(async c => { for (const u of urls) { if (!(await c.match(u))) { try { const r = await fetch(u); if (r.ok) await c.put(u, r); } catch (x) { /* offline */ } } } trim(IMG); }));
});
