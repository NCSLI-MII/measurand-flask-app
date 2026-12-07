#
# Distributed under terms of the Copyright © 2022 National Research Council Canada. license.
"""
Read-only access to the pinned seed resources declared in resources.lock.json.

The lock file is maintained by scripts/fetch_resources.py (fetch / update);
this module only resolves where a pinned resource is installed, so seeding
defaults and tests never hard-code data paths or versions.
"""

from __future__ import annotations

import json
from functools import cache, lru_cache
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
LOCK_PATH = REPO_ROOT / "resources.lock.json"
INSTALL_ROOT = REPO_ROOT / "resources" / "repo"


@cache
def load_lock(path: Path = LOCK_PATH) -> dict:
    return json.loads(Path(path).read_text())


def resource_path(name: str, key: str, install_root: Path = INSTALL_ROOT) -> Path:
    """Installed location of ``paths[key]`` for lock entry ``name``."""
    entry = load_lock().get(name)
    if entry is None or key not in entry.get("paths", {}):
        raise KeyError(f"resources.lock.json has no path {key!r} for {name!r}")
    return Path(install_root) / name / entry["paths"][key]


def pinned_tag(name: str) -> str:
    return load_lock()[name]["tag"]


def mlayer_manifest_counts() -> dict[str, int]:
    """Row counts per collection from the pinned m-layer manifest.json."""
    manifest = resource_path("m-layer", "json_dir") / "manifest.json"
    collections = json.loads(manifest.read_text()).get("collections", {})
    return {name: entry["row_count"] for name, entry in collections.items()}
