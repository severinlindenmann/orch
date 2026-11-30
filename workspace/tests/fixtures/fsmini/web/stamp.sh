#!/bin/sh
# Give the page's own files a version in index.html (?v=<hash of the file>), so a browser never keeps an old copy
# after a change. Not a build step: the pages work without it; run it after changing a .js or .css file.
cd "$(dirname "$0")"
for f in api.js kit.js icons-more.js app.js style.css map.css ui.css data.css; do
  h=$(shasum "$f" | cut -c1-8)
  sed -i '' -E "s#(href|src)=\"$f(\?v=[0-9a-f]*)?\"#\1=\"$f?v=$h\"#" index.html
done
grep -o -E '"[a-z-]+\.(js|css)\?v=[0-9a-f]+"' index.html
