#!/usr/bin/env python3
#
# Distributed under terms of the Copyright © 2022 National Research Council Canada. license.
"""
Fetch, verify and update the pinned seed resources listed in resources.lock.json.

The lock file is the single source of the data pins. Each entry is a tagged
GitHub source tarball::

    "m-layer": {
      "repo": "NCSLI-MII/m-layer",
      "tag": "v1.1.0",
      "url": "https://github.com/NCSLI-MII/m-layer/archive/refs/tags/v1.1.0.tar.gz",
      "files": {"source/json/manifest.json": "<sha256>", ...},   # pinned file contents
      "manifests": ["source/json/manifest.json"],                # m-layer style manifests
      "paths": {"json_dir": "source/json", ...}                  # named paths for consumers
    }

Verification is on *file contents*, not tarball bytes (GitHub may regenerate
archive tarballs). Every collection listed in a manifest
(``collections.<name>.file`` / ``.sha256``) is checked too; pin the manifest
itself under ``files`` so the chain is anchored.

Commands (run from anywhere; paths are relative to the repository root)::

    fetch_resources.py fetch [NAME...]        download + verify + install (no-op if current)
    fetch_resources.py check [NAME...]        verify installed copies; never download
    fetch_resources.py update NAME TAG        re-pin NAME to TAG: download, hash, verify,
                                              install, rewrite resources.lock.json
    fetch_resources.py list                   "NAME TAG" per entry
    fetch_resources.py stamp                  pin lines for init.sh's database stamp
    fetch_resources.py path NAME KEY          installed path of paths[KEY]

Standard library only, so it runs before ``uv sync`` (CI, Docker builder).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_LOCK = REPO_ROOT / "resources.lock.json"
DEFAULT_DEST = REPO_ROOT / "resources" / "repo"
PIN_FILE = ".pin"


class VerificationError(Exception):
    pass


# --- lock file -------------------------------------------------------------


def load_lock(path: Path) -> dict:
    lock = json.loads(path.read_text())
    for name, entry in lock.items():
        missing = {"repo", "tag", "url", "files"} - entry.keys()
        if missing:
            raise SystemExit(f"{path}: entry {name!r} missing {sorted(missing)}")
        entry.setdefault("manifests", [])
        entry.setdefault("paths", {})
    return lock


def write_lock(path: Path, lock: dict) -> None:
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(lock, indent=2) + "\n")
    tmp.replace(path)


def select(lock: dict, names: list[str]) -> list[str]:
    unknown = [n for n in names if n not in lock]
    if unknown:
        raise SystemExit(f"unknown resource(s) {unknown}; lock has {list(lock)}")
    return names or list(lock)


def tag_url(repo: str, tag: str) -> str:
    return f"https://github.com/{repo}/archive/refs/tags/{tag}.tar.gz"


# --- verification ----------------------------------------------------------


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def verify_tree(root: Path, files: dict[str, str], manifests: list[str]) -> int:
    """Raise VerificationError on any mismatch; return number of files checked."""
    errors = []
    checked = 0
    for rel, expected in files.items():
        path = root / rel
        if not path.is_file():
            errors.append(f"missing {rel}")
            continue
        checked += 1
        actual = sha256_file(path)
        if actual != expected:
            errors.append(f"sha256 mismatch {rel}: expected {expected}, got {actual}")

    for rel in manifests:
        manifest_path = root / rel
        if not manifest_path.is_file():
            errors.append(f"missing manifest {rel}")
            continue
        collections = json.loads(manifest_path.read_text()).get("collections", {})
        if not collections:
            errors.append(f"manifest {rel} lists no collections")
        for name, item in collections.items():
            path = manifest_path.parent / item["file"]
            if not path.is_file():
                errors.append(f"missing {name}: {path.relative_to(root)}")
                continue
            checked += 1
            if sha256_file(path) != item["sha256"]:
                errors.append(f"sha256 mismatch {name}: {path.relative_to(root)}")

    if errors:
        raise VerificationError("\n  ".join([f"{root}:"] + errors))
    return checked


def stamp_for(entry: dict) -> dict:
    return {"url": entry["url"], "files": entry["files"], "manifests": entry["manifests"]}


def read_stamp(dest: Path) -> dict | None:
    try:
        return json.loads((dest / PIN_FILE).read_text())
    except (OSError, ValueError):
        return None


# --- download / install ----------------------------------------------------


def download(url: str, target: Path) -> None:
    print(f"Downloading {url}", flush=True)
    req = urllib.request.Request(url, headers={"User-Agent": "miiflask-fetch-resources"})
    with urllib.request.urlopen(req, timeout=120) as resp, target.open("wb") as out:
        shutil.copyfileobj(resp, out)


def download_and_extract(url: str, workdir: Path) -> Path:
    """Download a GitHub archive into workdir and return its single top-level directory."""
    tarball = workdir / "src.tar.gz"
    download(url, tarball)
    out = workdir / "x"
    out.mkdir()
    with tarfile.open(tarball, "r:gz") as tar:
        tar.extractall(out, filter="data")
    roots = [p for p in out.iterdir() if p.is_dir()]
    if len(roots) != 1:
        raise VerificationError(f"expected one top-level directory in {url}, got {roots}")
    return roots[0]


def install(root: Path, entry: dict, dest: Path) -> None:
    (root / PIN_FILE).write_text(json.dumps(stamp_for(entry), indent=2) + "\n")
    if dest.exists():
        shutil.rmtree(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(root), dest)


def is_current(name: str, entry: dict, dest: Path) -> bool:
    """True if dest holds a verified copy of entry; raise VerificationError if pinned but corrupt."""
    if read_stamp(dest) != stamp_for(entry):
        return False
    n = verify_tree(dest, entry["files"], entry["manifests"])
    print(f"{name} {entry['tag']}: present and verified ({n} files)")
    return True


# --- commands --------------------------------------------------------------


def cmd_fetch(args, lock) -> int:
    for name in select(lock, args.names):
        entry, dest = lock[name], args.dest / name
        try:
            if is_current(name, entry, dest):
                continue
        except VerificationError as exc:
            print(f"{name}: installed copy failed verification, re-fetching\n  {exc}")
        with tempfile.TemporaryDirectory(prefix=f"fetch-{name}-") as tmp:
            root = download_and_extract(entry["url"], Path(tmp))
            n = verify_tree(root, entry["files"], entry["manifests"])
            install(root, entry, dest)
        print(f"{name} {entry['tag']}: installed {dest} ({n} files verified)")
    return 0


def cmd_check(args, lock) -> int:
    status = 0
    for name in select(lock, args.names):
        if not is_current(name, lock[name], args.dest / name):
            print(f"{name}: missing at {args.dest / name} or pinned to a different version", file=sys.stderr)
            status = 1
    return status


def cmd_update(args, lock) -> int:
    """Re-pin one entry to a new tag: same pinned file paths, new checksums."""
    if args.name not in lock:
        raise SystemExit(f"unknown resource {args.name!r}; lock has {list(lock)}")
    old = lock[args.name]
    new = dict(old, tag=args.tag, url=tag_url(old["repo"], args.tag))

    with tempfile.TemporaryDirectory(prefix=f"update-{args.name}-") as tmp:
        root = download_and_extract(new["url"], Path(tmp))
        missing = [rel for rel in old["files"] if not (root / rel).is_file()]
        missing += [f"paths.{k}={rel}" for k, rel in old["paths"].items() if not (root / rel).exists()]
        if missing:
            raise VerificationError(f"{args.name} {args.tag} lacks pinned paths: {missing}")
        new["files"] = {rel: sha256_file(root / rel) for rel in old["files"]}
        # The new manifest must be self-consistent before we pin it.
        n = verify_tree(root, new["files"], new["manifests"])
        install(root, new, args.dest / args.name)

    lock[args.name] = new
    write_lock(args.lock, lock)
    print(f"{args.name}: {old['tag']} -> {args.tag} ({n} files verified)")
    for rel, digest in new["files"].items():
        mark = "" if old["files"].get(rel) == digest else "  (changed)"
        print(f"  {rel} {digest}{mark}")
    print(f"Updated {args.lock.relative_to(REPO_ROOT) if args.lock.is_relative_to(REPO_ROOT) else args.lock};"
          " run the tests, then commit it.")
    return 0


def cmd_list(args, lock) -> int:
    for name, entry in lock.items():
        print(f"{name} {entry['tag']}")
    return 0


def cmd_stamp(args, lock) -> int:
    for name, entry in lock.items():
        digests = " ".join(entry["files"][rel] for rel in sorted(entry["files"]))
        print(f"{name} {entry['tag']} {digests}")
    return 0


def cmd_path(args, lock) -> int:
    entry = lock.get(args.name)
    if entry is None or args.key not in entry["paths"]:
        raise SystemExit(f"no path {args.key!r} for resource {args.name!r}")
    print(args.dest / args.name / entry["paths"][args.key])
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Fetch, verify and update pinned seed resources.")
    parser.add_argument("--lock", type=Path, default=DEFAULT_LOCK, help="lock file (default: %(default)s)")
    parser.add_argument("--dest", type=Path, default=DEFAULT_DEST, help="install root (default: %(default)s)")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("fetch", help="download, verify and install (no-op if current)")
    p.add_argument("names", nargs="*")
    p.set_defaults(func=cmd_fetch)

    p = sub.add_parser("check", help="verify installed copies; never download")
    p.add_argument("names", nargs="*")
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("update", help="re-pin a resource to a new tag and rewrite the lock file")
    p.add_argument("name")
    p.add_argument("tag")
    p.set_defaults(func=cmd_update)

    sub.add_parser("list", help="print NAME TAG per resource").set_defaults(func=cmd_list)
    sub.add_parser("stamp", help="print pin lines for the database stamp").set_defaults(func=cmd_stamp)

    p = sub.add_parser("path", help="print the installed path of a named resource path")
    p.add_argument("name")
    p.add_argument("key")
    p.set_defaults(func=cmd_path)

    args = parser.parse_args(argv)
    args.dest = args.dest.resolve()
    args.lock = args.lock.resolve()
    lock = load_lock(args.lock)
    try:
        return args.func(args, lock)
    except VerificationError as exc:
        print(f"Verification failed: {exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"Fetch failed: {exc}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
