# web/: the reader pages

Plain HTML, CSS and scripts, no build step, vendored libraries in `lib/` (Leaflet 1.9.4, topojson-client,
Lucide icons, Natural Earth countries, severin.io brand). Every path is relative, so the site runs under a prefix.

| File | What |
|---|---|
| `index.html` | the page; a tiny head script sets the theme and text size before the first paint |
| `api.js` | the only code that calls the server (`docs/api.md`, and the preview API of `mini preview`) |
| `kit.js` | photo URLs, the map (land, street tiles close in) and the thread (route, head, figures) |
| `app.js` | everything else: sheet, days, weather, budget, trips, replay, sign-in, comments, hearts, sync bar |
| `style.css`, `map.css`, `ui.css`, `data.css` | in this order; `html:root` in front of a rule keeps the weight it had in the mockup |
| `stamp.sh` | after changing a .js or .css file: puts `?v=<hash>` on it in index.html, so no browser keeps an old copy |
| `sw.js` | caches versioned photos, tiles and trip JSON; never sign-in, comments or preview calls |

Run it: `WEB_DIR=$PWD/web` for the server, or `mini preview --web web`. The sync bar shows only when
`api/preview` answers (mini preview).

The server signals the optional parts, so the page asks only for what exists: `"plan": true` in
`api/index.json`, `"figures": true` (or a path) on a trip.

Made from the round-7 mockup with the owner's choices frozen in (FERN-17). Not in `docs/api.md` yet, so the page
hides them until the server has them: `api/plan.json` (the 2027 plan and its open places), `figures/<trip>.svg`,
a `route` per trip in `api/index.json` (thin lines of earlier trips), photo hearts and the names behind hearts.
