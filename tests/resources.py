"""
Locations of the pinned seed resources (resources.lock.json) for tests.

Tests that need them call ``require_resources(self, ...)``. Locally a missing
resource skips the test with a hint; with MIIFLASK_REQUIRE_RESOURCES=1 (set in
CI) it fails instead, so CI can never pass by silently skipping.
"""

import os
import unittest
from pathlib import Path

from miiflask.seed_resources import REPO_ROOT, resource_path

MLAYER_JSON_DIR = resource_path("m-layer", "json_dir")
MLAYER_SQL_DUMP = resource_path("m-layer", "sql_dump")
TAXONOMY_XML = resource_path("measurand-taxonomy", "taxonomy_xml")

HINT = "run `sh init.sh --fetch-only` to fetch the pinned seed resources"


def _missing_message(paths) -> str | None:
    missing = [str(p.relative_to(REPO_ROOT)) for p in paths if not p.exists()]
    return f"missing seed resources {missing}; {HINT}" if missing else None


def require_resources(testcase, *paths: Path) -> None:
    """For setUp/test methods."""
    message = _missing_message(paths)
    if message is None:
        return
    if os.environ.get("MIIFLASK_REQUIRE_RESOURCES") == "1":
        testcase.fail(message)
    testcase.skipTest(message)


def require_resources_for_class(*paths: Path) -> None:
    """For setUpClass: raise SkipTest locally, AssertionError in CI."""
    message = _missing_message(paths)
    if message is None:
        return
    if os.environ.get("MIIFLASK_REQUIRE_RESOURCES") == "1":
        raise AssertionError(message)
    raise unittest.SkipTest(message)
