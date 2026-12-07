#!/usr/bin/env python3
#
# Distributed under terms of the Copyright © 2022 National Research Council Canada. license.
"""
Fetch and verify one pinned seed resource (a tagged GitHub source tarball).

The pins themselves (URL, tag, content checksums) live in ``init.sh``; this
script only does the work so that init.sh, CI and the Docker build share one
implementation. Standard library only, so it can run before ``uv sync``.

Verification is on *file contents*, not on the tarball bytes, because GitHub
may regenerate archive tarballs with different compression:

* ``--verify PATH=SHA256`` checks a file inside the extracted tree.
* ``--manifest PATH`` checks every collection listed in an m-layer style
  ``manifest.json`` (``collections.<name>.file`` / ``.sha256``) next to it.
  Pin the manifest itself with ``--verify`` so the chain is anchored.

A ``.pin`` stamp in the destination records the URL and checksums. If it
matches and verification passes, nothing is downloaded (offline re-runs, e.g.
container start after the image was built with resources baked in).

Examples::

    fetch_resources.py fetch --name m-layer --url URL --dest resources/repo \\
        --verify source/json/manifest.json=<sha> --manifest source/json/manifest.json
    fetch_resources.py hash --url URL source/json/manifest.json   # print pins for a new tag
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

PIN_FILE = ".pin"


class VerificationError(Exception):
    pass


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def parse_verify(items: list[str]) -> dict[str, str]:
    pins = {}
    for item in items:
        path, sep, digest = item.partition("=")
        if not sep or len(digest) != 64:
            raise SystemExit(f"--verify expects PATH=SHA256, got {item!r}")
        pins[path] = digest.lower()
    return pins


def verify_tree(root: Path, pins: dict[str, str], manifests: list[str]) -> int:
    """Raise VerificationError on any mismatch; return number of files checked."""
    errors = []
    checked = 0
    for rel, expected in pins.items():
        path = root / rel
        if not path.is_file():
            errors.append(f"missing {rel}")
            continue
        actual = sha256_file(path)
        checked += 1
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
        for name, entry in collections.items():
            path = manifest_path.parent / entry["file"]
            if not path.is_file():
                errors.append(f"missing {name}: {path.relative_to(root)}")
                continue
            checked += 1
            if sha256_file(path) != entry["sha256"]:
                errors.append(f"sha256 mismatch {name}: {path.relative_to(root)}")

    if errors:
        raise VerificationError("\n  ".join([f"{root}:"] + errors))
    return checked


def stamp_for(url: str, pins: dict[str, str], manifests: list[str]) -> dict:
    return {"url": url, "verify": pins, "manifest": manifests}


def read_stamp(dest: Path) -> dict | None:
    try:
        return json.loads((dest / PIN_FILE).read_text())
    except (OSError, ValueError):
        return None


def download(url: str, target: Path) -> None:
    print(f"Downloading {url}", flush=True)
    req = urllib.request.Request(url, headers={"User-Agent": "miiflask-fetch-resources"})
    with urllib.request.urlopen(req, timeout=120) as resp, target.open("wb") as out:
        shutil.copyfileobj(resp, out)


def extract_single_root(tarball: Path, workdir: Path) -> Path:
    """Extract a GitHub archive (one top-level directory) and return that directory."""
    workdir.mkdir(parents=True, exist_ok=True)
    with tarfile.open(tarball, "r:gz") as tar:
        tar.extractall(workdir, filter="data")
    roots = [p for p in workdir.iterdir() if p.is_dir()]
    if len(roots) != 1:
        raise VerificationError(f"expected one top-level directory in {tarball.name}, got {roots}")
    return roots[0]


def cmd_fetch(args) -> int:
    pins = parse_verify(args.verify)
    dest = Path(args.dest) / args.name
    stamp = stamp_for(args.url, pins, args.manifest)

    if read_stamp(dest) == stamp:
        try:
            n = verify_tree(dest, pins, args.manifest)
            print(f"{args.name}: pinned copy present and verified ({n} files), skipping download")
            return 0
        except VerificationError as exc:
            if args.check:
                raise
            print(f"{args.name}: existing copy failed verification, re-fetching\n  {exc}")
    elif args.check:
        print(f"{args.name}: missing at {dest} or pinned to a different version", file=sys.stderr)
        return 1

    with tempfile.TemporaryDirectory(prefix=f"fetch-{args.name}-") as tmp:
        tmp = Path(tmp)
        tarball = tmp / "src.tar.gz"
        download(args.url, tarball)
        root = extract_single_root(tarball, tmp / "x")
        n = verify_tree(root, pins, args.manifest)
        (root / PIN_FILE).write_text(json.dumps(stamp, indent=2) + "\n")
        if dest.exists():
            shutil.rmtree(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(root), dest)
    print(f"{args.name}: installed {dest} ({n} files verified)")
    return 0


def cmd_hash(args) -> int:
    """Download URL and print PATH=SHA256 lines, for bumping pins in init.sh."""
    with tempfile.TemporaryDirectory(prefix="fetch-hash-") as tmp:
        tmp = Path(tmp)
        tarball = tmp / "src.tar.gz"
        download(args.url, tarball)
        root = extract_single_root(tarball, tmp / "x")
        for rel in args.paths:
            print(f"{rel}={sha256_file(root / rel)}")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Fetch and verify a pinned seed resource.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    f = sub.add_parser("fetch", help="download, verify and install one resource")
    f.add_argument("--name", required=True, help="directory name under --dest")
    f.add_argument("--url", required=True, help="source tarball URL")
    f.add_argument("--dest", default="resources/repo")
    f.add_argument("--verify", action="append", default=[], metavar="PATH=SHA256")
    f.add_argument("--manifest", action="append", default=[], metavar="PATH")
    f.add_argument("--check", action="store_true", help="verify the installed copy only; never download")
    f.set_defaults(func=cmd_fetch)

    h = sub.add_parser("hash", help="print PATH=SHA256 pins for files in a tarball")
    h.add_argument("--url", required=True)
    h.add_argument("paths", nargs="+")
    h.set_defaults(func=cmd_hash)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except VerificationError as exc:
        print(f"Verification failed: {exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"Fetch failed: {exc}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
