"""
Full databases seeded from the pinned resources, built once per test run.

test_dbinit checks the seeding itself; test_crawl crawls the app against the
JSON database. Seeding goes through ``dbinit.main``, the same call init.sh uses.
"""

import atexit
import tempfile
from pathlib import Path

import dbinit
from tests.resources import MLAYER_JSON_DIR, MLAYER_SQL_DUMP, TAXONOMY_XML, require_resources_for_class

_SEEDED: dict = {}
_TMP: list = []


def _tmpdir() -> Path:
    if not _TMP:
        tmp = tempfile.TemporaryDirectory()
        atexit.register(tmp.cleanup)  # shared across test modules; remove at exit
        _TMP.append(tmp)
    return Path(_TMP[0].name)


def json_database() -> tuple[Path, int]:
    """JSON (deployment path) database with the strict taxonomy roundtrip: (path, exit status)."""
    require_resources_for_class(MLAYER_JSON_DIR, TAXONOMY_XML)
    if "json" not in _SEEDED:
        db = _tmpdir() / "json.db"
        rc = dbinit.main(["--log-level", "WARNING", "json", "--sqlite", str(db), "--drop-create", "--strict"])
        _SEEDED["json"] = (db, rc)
    return _SEEDED["json"]


def sql_dump_database() -> tuple[Path, int]:
    """SQL-dump database: (path, exit status)."""
    require_resources_for_class(MLAYER_SQL_DUMP, TAXONOMY_XML)
    if "sql" not in _SEEDED:
        db = _tmpdir() / "sql.db"
        rc = dbinit.main(["--log-level", "WARNING", "sql-dump", "--sqlite", str(db), "--drop-create",
                          "--skip-taxonomy-roundtrip"])
        _SEEDED["sql"] = (db, rc)
    return _SEEDED["sql"]
