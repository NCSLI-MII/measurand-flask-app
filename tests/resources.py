"""
Locations of the pinned seed resources (see init.sh) for tests.

Tests that need them call ``require_resources(self, ...)``. Locally a missing
resource skips the test with a hint; with MIIFLASK_REQUIRE_RESOURCES=1 (set in
CI) it fails instead, so CI can never pass by silently skipping.
"""

import os
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
RESOURCES = REPO_ROOT / "resources" / "repo"

MLAYER_JSON_DIR = RESOURCES / "m-layer" / "source" / "json"
MLAYER_SQL_DUMP = RESOURCES / "m-layer" / "source" / "sqldump" / "m_layer.dmp"
TAXONOMY_XML = RESOURCES / "measurand-taxonomy" / "MeasurandTaxonomyCatalog.xml"

HINT = "run `sh init.sh --fetch-only` to fetch the pinned seed resources"


def require_resources(testcase, *paths: Path) -> None:
    missing = [str(p.relative_to(REPO_ROOT)) for p in paths if not p.exists()]
    if not missing:
        return
    message = f"missing seed resources {missing}; {HINT}"
    if os.environ.get("MIIFLASK_REQUIRE_RESOURCES") == "1":
        testcase.fail(message)
    testcase.skipTest(message)
