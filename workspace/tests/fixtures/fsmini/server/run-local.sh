#!/bin/sh
# Run against a data dir (default work/data, real content copy). Binds 127.0.0.1 only.
cd "$(dirname "$0")"
export HOST=127.0.0.1 PORT=${PORT:-8801} DATA_DIR=${DATA_DIR:-$PWD/work/data} WEB_DIR=$PWD/web
export MINI_SYNC_TOKEN=${MINI_SYNC_TOKEN:-sync-test} MINI_GPS_TOKEN=${MINI_GPS_TOKEN:-gps-test} MINI_SECRET=${MINI_SECRET:-dev-secret-change-me}
exec ./target/release/server
