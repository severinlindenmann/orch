# Fernscout mini: publish scan fixture (ORCH-2573)

A copy of the public app github.com/severinlindenmann/fernscout-mini (MIT, see LICENSE), taken on 30 Nov 2026,
as Fernscout publishes it with `orch publish app`:

- `server/`: branch FERN-26-mini-mail (Rust server with sign-in, mail, teaser, tests)
- `web/`: branch FERN-17-web (web app, bundled Leaflet and icons)
- `demo-content/content/`: the demo trip of the Mini GPS demo server (`example/content`, one photo kept)
- `ios/`: branch FERN-14-ios-gps (Mini GPS app sources and tests)

Left out to keep the repo small: five demo photos and `web/lib/countries-50m.json` (map data, 750 KB; it
passes the scan too). Do not edit these files to make the scan pass: the scan must pass the app as it is
(tests/test_secret_scan_fernscout_app.py).
