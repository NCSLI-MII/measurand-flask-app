#!/usr/bin/env bash
set -euo pipefail

DATA_DIR="${APP_DATA_DIR:-/home/data/mii}"

echo "Starting miiflask container"
echo "APP_DATA_DIR=$DATA_DIR"

# Seeds on first start, and re-seeds when the database stamp differs from this
# image (new data pins, model or seeder changes, or a new MIIFLASK_SEED_TOKEN).
# Otherwise a no-op. See docs/deployment.md.
sh /app/init.sh "$DATA_DIR"

echo "Starting gunicorn"
exec gunicorn --bind 0.0.0.0:8000 -w 1 wsgi:application
