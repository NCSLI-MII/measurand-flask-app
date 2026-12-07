"""
Locations of the pinned seed resources (resources.lock.json) for tests.

Tests that need them call ``require_resources(self, ...)``. Locally a missing
resource skips the test with a hint; with MIIFLASK_REQUIRE_RESOURCES=1 (set in
CI) it fails instead, so CI can never pass by silently skipping.
"""

import json
import os
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
RESOURCES = REPO_ROOT / "resources" / "repo"
LOCK = json.loads((REPO_ROOT / "resources.lock.json").read_text())


def resource_path(name: str, key: str) -> Path:
    """Installed path of ``paths[key]`` for lock entry ``name``."""
    return RESOURCES / name / LOCK[name]["paths"][key]


MLAYER_JSON_DIR = resource_path("m-layer", "json_dir")
MLAYER_SQL_DUMP = resource_path("m-layer", "sql_dump")
TAXONOMY_XML = resource_path("measurand-taxonomy", "taxonomy_xml")

HINT = "run `sh init.sh --fetch-only` to fetch the pinned seed resources"


def require_resources(testcase, *paths: Path) -> None:
    missing = [str(p.relative_to(REPO_ROOT)) for p in paths if not p.exists()]
    if not missing:
        return
    message = f"missing seed resources {missing}; {HINT}"
    if os.environ.get("MIIFLASK_REQUIRE_RESOURCES") == "1":
        testcase.fail(message)
    testcase.skipTest(message)
