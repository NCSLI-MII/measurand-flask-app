#!/usr/bin/env python3
#
# Distributed under terms of the Copyright © 2022 National Research Council Canada. license.
"""
Helpers for init.sh's re-seed decision (see docs/deployment.md).

  seed_stamp.py fingerprint      print "schema", "seeder" and "kcdb" sha256 lines
  seed_stamp.py verify-db PATH   exit non-zero unless PATH looks like a usable seed

The schema fingerprint hashes the SQLite DDL of every ORM table, so any model
change that alters tables triggers a re-seed. The seeder fingerprint hashes the
seeding code, so importer fixes that change data (but not tables) also re-seed.
The kcdb fingerprint hashes the committed KCDB files (resources/kcdb), which are
not in resources.lock.json, so a new CMC file also re-seeds.
Both run from the repository root (init.sh cd's there).
"""

from __future__ import annotations

import hashlib
import sqlite3
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

# Code whose behaviour determines the seeded data. Keep in sync with init.sh.
SEEDER_PATHS = ["dbinit.py", "miiflask/mappers"]
# Files under SEEDER_PATHS that never affect seeded data (editing them must not
# trigger a production re-seed).
SEEDER_EXCLUDE = {"miiflask/mappers/compare.py"}

# Committed seed data outside resources.lock.json (loaded by dbinit.py --kcdb).
KCDB_DIR = "resources/kcdb"

# Tables that must be non-empty after a successful seed.
REQUIRED_TABLES = ["aspect", "quantity", "scale", "unit", "conversion_cast", "represented_quantity", "measurandtaxon",
                   "kcdbcmc"]


def schema_fingerprint() -> str:
    sys.path.insert(0, str(REPO_ROOT))
    from sqlalchemy.dialects import sqlite
    from sqlalchemy.schema import CreateTable

    import miiflask.flask.models  # noqa: F401  (registers every table on Base.metadata)
    from miiflask.flask.db import Base

    dialect = sqlite.dialect()
    ddl = sorted(str(CreateTable(t).compile(dialect=dialect)).strip() for t in Base.metadata.tables.values())
    return hashlib.sha256("\n".join(ddl).encode()).hexdigest()


def seeder_fingerprint() -> str:
    h = hashlib.sha256()
    for rel in SEEDER_PATHS:
        path = REPO_ROOT / rel
        files = sorted(path.rglob("*.py")) if path.is_dir() else [path]
        for f in files:
            if str(f.relative_to(REPO_ROOT)) in SEEDER_EXCLUDE:
                continue
            h.update(str(f.relative_to(REPO_ROOT)).encode() + b"\0" + f.read_bytes() + b"\0")
    return h.hexdigest()


def kcdb_fingerprint() -> str:
    h = hashlib.sha256()
    for f in sorted((REPO_ROOT / KCDB_DIR).glob("*.json")):
        h.update(f.name.encode() + b"\0" + f.read_bytes() + b"\0")
    return h.hexdigest()


def verify_db(path: str) -> int:
    try:
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        empty = [t for t in REQUIRED_TABLES if con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] == 0]
        con.close()
    except sqlite3.Error as exc:
        print(f"verify-db: {path}: {exc}", file=sys.stderr)
        return 1
    if empty:
        print(f"verify-db: {path}: empty tables {empty}", file=sys.stderr)
        return 1
    return 0


def main(argv: list[str]) -> int:
    if argv[:1] == ["fingerprint"]:
        print(f"schema {schema_fingerprint()}")
        print(f"seeder {seeder_fingerprint()}")
        print(f"kcdb {kcdb_fingerprint()}")
        return 0
    if argv[:1] == ["verify-db"] and len(argv) == 2:
        return verify_db(argv[1])
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
