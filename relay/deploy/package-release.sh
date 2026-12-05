#!/bin/sh
# Package a built Linux binary of the relay or publish server; no network or installation side effects.
set -eu
[ "$#" -eq 4 ] || { echo 'Usage: package-release.sh <binary> <x86_64|aarch64> <relay-vVERSION|publish-vVERSION> <output-dir>' >&2; exit 1; }
BIN=$1; ARCH=$2; TAG=$3; OUT=$4
case "$ARCH" in x86_64|aarch64) ;; *) echo 'Choose x86_64 or aarch64.' >&2; exit 1 ;; esac
case "$TAG" in
    relay-v[0-9]*) SVC=relay ;;
    publish-v[0-9]*) SVC=publish ;;
    *) echo 'Use a relay-vVERSION or publish-vVERSION tag.' >&2; exit 1 ;;
esac
case "$TAG" in *[!a-zA-Z0-9._-]*) echo 'Use a tag without path characters.' >&2; exit 1 ;; esac
mkdir -p "$OUT"
install -m 0755 "$BIN" "$OUT/orch-$SVC-linux-$ARCH"
COPYFILE_DISABLE=1 tar -czf "$OUT/$SVC-deploy-$TAG.tar.gz" -C "$(dirname "$0")/../../$SVC" deploy
(cd "$OUT" && sha256sum "orch-$SVC-linux-$ARCH" > "orch-$SVC-linux-$ARCH.sha256" && sha256sum "$SVC-deploy-$TAG.tar.gz" > "$SVC-deploy-$TAG.tar.gz.sha256")
