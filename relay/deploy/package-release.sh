#!/bin/sh
# Package a built Linux binary; no network or installation side effects.
set -eu
[ "$#" -eq 4 ] || { echo 'Usage: package-release.sh <binary> <x86_64|aarch64> <relay-vVERSION> <output-dir>' >&2; exit 1; }
BIN=$1; ARCH=$2; TAG=$3; OUT=$4
case "$ARCH" in x86_64|aarch64) ;; *) echo 'Choose x86_64 or aarch64.' >&2; exit 1 ;; esac
case "$TAG" in relay-v[0-9]* ) ;; *) echo 'Use a relay-vVERSION tag.' >&2; exit 1 ;; esac
case "$TAG" in *[!a-zA-Z0-9._-]*) echo 'Use a relay-vVERSION tag without path characters.' >&2; exit 1 ;; esac
mkdir -p "$OUT"
install -m 0755 "$BIN" "$OUT/orch-relay-linux-$ARCH"
COPYFILE_DISABLE=1 tar -czf "$OUT/relay-deploy-$TAG.tar.gz" -C "$(dirname "$0")/.." deploy
(cd "$OUT" && sha256sum "orch-relay-linux-$ARCH" > "orch-relay-linux-$ARCH.sha256" && sha256sum "relay-deploy-$TAG.tar.gz" > "relay-deploy-$TAG.tar.gz.sha256")
