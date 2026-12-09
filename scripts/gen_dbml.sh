#!/bin/sh
#
# Generate the DBML description of the ORM schema (docs/schema.dbml).
#
#   scripts/gen_dbml.sh [OUTPUT]      default OUTPUT: docs/schema.dbml
#
# Builds an empty SQLite database from the SQLAlchemy models
# (scripts/build_schema_db.py) and introspects it with dbml-tools. SQLite keeps
# no table/column comments, so the DBML has no notes; comments live in the
# models. CI regenerates the file and fails if it differs from the committed one.
#
# Needs dbml-tools on PATH (or DBML_TOOLS=/path/to/dbml-tools):
#   go install github.com/mevdschee/dbml-tools@7d3da4004bfb5eda418cd0275fbfc1c841f5a743
# PYTHON defaults to "uv run python".
set -eu

cd "$(dirname "$0")/.."
OUT=${1:-docs/schema.dbml}
PYTHON=${PYTHON:-uv run python}
DBML_TOOLS=${DBML_TOOLS:-dbml-tools}

TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT

$PYTHON scripts/build_schema_db.py "$TMP/schema.db"
"$DBML_TOOLS" todbml --normalize "sqlite:///$TMP/schema.db" > "$TMP/schema.dbml"

if ! grep -q '^Table' "$TMP/schema.dbml"; then
    echo "gen_dbml.sh: generated DBML has no tables" >&2
    exit 1
fi
"$DBML_TOOLS" check "$TMP/schema.dbml"

mkdir -p "$(dirname "$OUT")"
cp "$TMP/schema.dbml" "$OUT"
echo "wrote $OUT"
