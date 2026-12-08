#! /bin/sh
#
# init.sh
# Copyright (C) 2026 Ryan Mackenzie White <ryan.white@nrc-cnrc.gc.ca>
#
# Distributed under terms of the Copyright © 2022 National Research Council Canada. license.
#
# Fetch the pinned seed resources into resources/repo and make sure
# DATA_DIR/miiflask.db is seeded from exactly those resources.
#
#   sh init.sh <DATA_DIR>          seed if needed (safe to run on every start)
#   sh init.sh <DATA_DIR> --force  re-seed even if the stamp matches
#   sh init.sh --fetch-only        fetch and verify resources only (CI, Docker build)
#   sh init.sh --check             verify resources already present; never download
#
# A re-seed is needed when DATA_DIR/miiflask.db is missing or its stamp
# (DATA_DIR/miiflask.db.pin) differs from what this release expects: the
# resource pins, the committed KCDB files, the ORM schema, the seeding code, and the optional
# MIIFLASK_SEED_TOKEN environment variable (change its value to force one
# re-seed where no shell is available, e.g. an Azure App Service setting).
# The new database is built beside the old one and swapped in only after it
# passes a sanity check; the previous one is kept as miiflask.db.prev.
# See docs/deployment.md.
#
# The resource pins (repos, tags, URLs, content checksums) live in
# resources.lock.json. To move a resource to a new tag:
#   python scripts/fetch_resources.py update m-layer v1.2.0
# then run the tests and commit resources.lock.json.
#
set -e

PYTHON="${PYTHON:-python}"   # may be multi-word, e.g. PYTHON="uv run python"
INSTALL_PREFIX="${INSTALL_PREFIX:-resources/repo}"
RESOURCES="$PYTHON scripts/fetch_resources.py --dest $INSTALL_PREFIX"

# DATA_DIR is relative to the caller's cwd; everything else runs from the repo root
case "$1" in
    ""|--*) ;;
    /*) DATA_DIR="$1" ;;
    *)  DATA_DIR="$PWD/$1" ;;
esac
cd "$(dirname "$0")"

expected_stamp() {
    $RESOURCES stamp
    $PYTHON scripts/seed_stamp.py fingerprint
    echo "token ${MIIFLASK_SEED_TOKEN:-}"
}

case "$1" in
    "")
        echo "Usage: sh init.sh <DATA_DIR> [--force] | --fetch-only | --check" >&2
        exit 1
        ;;
    --fetch-only)
        $RESOURCES fetch
        exit 0
        ;;
    --check)
        $RESOURCES check
        exit 0
        ;;
esac

FORCE=false
case "$2" in
    "") ;;
    --force|true) FORCE=true ;;   # "true" kept for compatibility; no longer wipes DATA_DIR
    *) echo "Unknown option: $2" >&2; exit 1 ;;
esac

DB="$DATA_DIR/miiflask.db"
PIN="$DB.pin"
mkdir -p "$DATA_DIR"
export APP_DATA_DIR="$DATA_DIR"

echo "Data directory: $DATA_DIR"
echo "Pinned resources (resources.lock.json):"
$RESOURCES list | sed 's/^/  /'

STAMP_NEW="$(expected_stamp)"

if [ "$FORCE" = true ]; then
    echo "Re-seed forced"
elif [ ! -f "$DB" ]; then
    echo "No database at $DB, seeding"
elif [ ! -f "$PIN" ]; then
    echo "Database has no stamp ($PIN), re-seeding"
elif [ "$(cat "$PIN")" != "$STAMP_NEW" ]; then
    echo "Database stamp differs from this release, re-seeding:"
    echo "$STAMP_NEW" | diff "$PIN" - | sed 's/^/  /' || true
else
    echo "Database is current, nothing to do"
    exit 0
fi

# Build beside the live database and swap in only on success. A unique name
# keeps concurrent starts (more than one instance) from writing the same file.
rm -f "$DB".new.*
NEW="$DB.new.$$"

seed() {
    $RESOURCES fetch &&
    JSON_DIR="$($RESOURCES path m-layer json_dir)" &&
    TAXONOMY_XML="$($RESOURCES path measurand-taxonomy taxonomy_xml)" &&
    $PYTHON dbinit.py json \
        --json-dir "$JSON_DIR" \
        --sqlite "$NEW" \
        --drop-create \
        --taxonomy-xml "$TAXONOMY_XML" \
        --skip-taxonomy-roundtrip \
        --kcdb &&
    $PYTHON scripts/seed_stamp.py verify-db "$NEW"
}

echo "Seeding $NEW ..."
if ! seed; then
    rm -f "$NEW"
    if [ -f "$DB" ]; then
        # The stamp is left as it was: a stamp mismatch will retry on the next
        # start; a forced re-seed (stamp already matching) will not.
        echo "ERROR: re-seed failed; keeping and serving the existing database" >&2
        exit 0
    fi
    echo "ERROR: seeding failed and there is no existing database" >&2
    exit 1
fi

if [ -f "$DB" ]; then
    mv -f "$DB" "$DB.prev"
    [ -f "$PIN" ] && mv -f "$PIN" "$PIN.prev"
fi
mv -f "$NEW" "$DB"
# Stamp last: if anything above was interrupted, the next start re-seeds.
echo "$STAMP_NEW" > "$PIN.tmp" && mv -f "$PIN.tmp" "$PIN"
echo "Database seeded: $DB"
