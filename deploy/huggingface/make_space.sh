#!/bin/sh
# Assemble a Docker Space folder: ./deploy/huggingface/make_space.sh <out_dir> <demo.db>
set -e
OUT="$1"; DB="$2"
[ -n "$OUT" ] && [ -f "$DB" ] || { echo "usage: make_space.sh <out_dir> <demo.db>"; exit 1; }
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
mkdir -p "$OUT/demo" "$OUT/deploy/huggingface"
cp -r "$ROOT/backend" "$OUT/backend" && rm -rf "$OUT/backend/tests" "$OUT"/backend/*.db* "$OUT/backend/.pytest_cache"
mkdir -p "$OUT/frontend" && (cd "$ROOT/frontend" && tar --exclude=node_modules --exclude=.next -cf - .) | (cd "$OUT/frontend" && tar -xf -)
cp "$ROOT/deploy/huggingface/Dockerfile" "$OUT/Dockerfile"
cp "$ROOT/deploy/huggingface/start.sh" "$OUT/deploy/huggingface/start.sh"
cp "$ROOT/deploy/huggingface/README.md" "$OUT/README.md"
cp "$DB" "$OUT/demo/demo.db"
find "$OUT" -name __pycache__ -type d -prune -exec rm -rf {} +
echo "Space ready in $OUT"
