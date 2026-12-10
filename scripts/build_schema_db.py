#!/usr/bin/env python3
#
# Distributed under terms of the Copyright © 2022 National Research Council Canada. license.
"""
Create an empty SQLite database with every ORM table (no data).

  build_schema_db.py PATH

Used by scripts/gen_dbml.sh, which introspects the database with dbml-tools to
produce docs/schema.dbml. Runs from any directory; PATH is replaced if it exists.
"""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print(__doc__.strip(), file=sys.stderr)
        return 2
    path = Path(argv[0]).resolve()

    sys.path.insert(0, str(REPO_ROOT))
    from sqlalchemy import create_engine

    import miiflask.flask.models  # noqa: F401  (registers every table on Base.metadata)
    from miiflask.flask.db import create_schema

    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    engine = create_engine(f"sqlite:///{path}")
    try:
        create_schema(engine)
    finally:
        engine.dispose()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
