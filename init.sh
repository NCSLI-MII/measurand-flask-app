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
# resource pins below, the ORM schema, the seeding code, and the optional
# MIIFLASK_SEED_TOKEN environment variable (change its value to force one
# re-seed where no shell is available, e.g. an Azure App Service setting).
# The new database is built beside the old one and swapped in only after it
# passes a sanity check; the previous one is kept as miiflask.db.prev.
# See docs/deployment.md.
#
# This file is the single source of the resource pins (URLs, tags, checksums).
# To bump a pin, change the tag and print the new checksums with:
#   python scripts/fetch_resources.py hash --url "<new URL>" <paths...>
#
set -e

# --- Pins --------------------------------------------------------------------

# MII measurand taxonomy catalog
TAXONOMY_NAME=measurand-taxonomy
TAXONOMY_TAG=v0.3.0-beta
TAXONOMY_URL="https://github.com/NCSLI-MII/measurand-taxonomy/archive/refs/tags/${TAXONOMY_TAG}.tar.gz"
TAXONOMY_XML=MeasurandTaxonomyCatalog.xml
TAXONOMY_XML_SHA256=49c9a039ddd7b00f03046229101b41fdef02e6d8ac58061e4ae039e377f6201c

# M-Layer: JSON collections (from api.mlayer.org) and SQL dump, validated upstream
MLAYER_NAME=m-layer
MLAYER_TAG=v1.1.0
MLAYER_URL="https://github.com/NCSLI-MII/m-layer/archive/refs/tags/${MLAYER_TAG}.tar.gz"
MLAYER_JSON_DIR=source/json
MLAYER_MANIFEST="${MLAYER_JSON_DIR}/manifest.json"
MLAYER_MANIFEST_SHA256=36d4a07debd8d086f1409221295eae69489a3cc497e4fcf734e69bfb115d0c15
MLAYER_SQL_DUMP=source/sqldump/m_layer.dmp
MLAYER_SQL_DUMP_SHA256=60bb1dd818dae1ce2e06945a5bed92691f4db68e96c8276bc86dba2974057ec2

# -----------------------------------------------------------------------------

PYTHON="${PYTHON:-python}"   # may be multi-word, e.g. PYTHON="uv run python"
INSTALL_PREFIX="${INSTALL_PREFIX:-resources/repo}"
FETCH="$PYTHON scripts/fetch_resources.py fetch --dest $INSTALL_PREFIX"

# DATA_DIR is relative to the caller's cwd; everything else runs from the repo root
case "$1" in
    ""|--*) ;;
    /*) DATA_DIR="$1" ;;
    *)  DATA_DIR="$PWD/$1" ;;
esac
cd "$(dirname "$0")"

fetch_resources() {
    # $1: optional --check
    $FETCH $1 --name "$TAXONOMY_NAME" --url "$TAXONOMY_URL" \
        --verify "$TAXONOMY_XML=$TAXONOMY_XML_SHA256"
    $FETCH $1 --name "$MLAYER_NAME" --url "$MLAYER_URL" \
        --verify "$MLAYER_MANIFEST=$MLAYER_MANIFEST_SHA256" \
        --manifest "$MLAYER_MANIFEST" \
        --verify "$MLAYER_SQL_DUMP=$MLAYER_SQL_DUMP_SHA256"
}

expected_stamp() {
    echo "$TAXONOMY_NAME $TAXONOMY_TAG $TAXONOMY_XML_SHA256"
    echo "$MLAYER_NAME $MLAYER_TAG $MLAYER_MANIFEST_SHA256 $MLAYER_SQL_DUMP_SHA256"
    $PYTHON scripts/seed_stamp.py fingerprint
    echo "token ${MIIFLASK_SEED_TOKEN:-}"
}

case "$1" in
    "")
        echo "Usage: sh init.sh <DATA_DIR> [--force] | --fetch-only | --check" >&2
        exit 1
        ;;
    --fetch-only)
        fetch_resources
        exit 0
        ;;
    --check)
        fetch_resources --check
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
echo "$TAXONOMY_NAME $TAXONOMY_TAG, $MLAYER_NAME $MLAYER_TAG"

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
    fetch_resources &&
    $PYTHON dbinit_sqldump.py json \
        --json-dir "$INSTALL_PREFIX/$MLAYER_NAME/$MLAYER_JSON_DIR" \
        --sqlite "$NEW" \
        --drop-create \
        --taxonomy-xml "$INSTALL_PREFIX/$TAXONOMY_NAME/$TAXONOMY_XML" \
        --skip-taxonomy-roundtrip &&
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
