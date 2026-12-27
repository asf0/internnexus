#!/usr/bin/env bash
set -euo pipefail
source "$(dirname "$0")/lib.sh"
base_url="${BENCH_BASE_URL:-http://127.0.0.1:3000}"
body_file="$(mktemp)"
trap 'rm -f "$body_file"' EXIT
# Next.js sets `compress: false` (Cloudflare compresses at the edge), so direct
# localhost fetches arrive uncompressed. Record both the raw transfer size and
# the gzip-compressed payload size explicitly.
wire_bytes="$(curl --silent --show-error --fail --compressed -o "$body_file" -w '%{size_download}' "$base_url/")"
gzip_bytes="$(gzip -c "$body_file" | wc -c | tr -d ' ')"
metric home_wire_bytes "$wire_bytes"
metric home_gzip_bytes "$gzip_bytes"
