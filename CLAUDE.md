# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

Flask app (`miiflask`) for browsing and managing NCSLI MII measurand, quantity, unit, scale and taxonomy metadata.
It loads two external data sources into one SQLite database: **M-Layer** (aspects, scales, units, systems,
dimensions, conversions/casts; JSON collections from `NCSLI-MII/m-layer`) and the **MII measurand taxonomy**
(`MeasurandTaxonomyCatalog.xml` from `NCSLI-MII/measurand-taxonomy`). The app also serializes "represented
quantities" (aspect + scale) as Cordra digital objects. Python 3.12 only (`>=3.12,<3.13`).

## Commands

```bash
uv sync --locked --all-groups                      # dev environment (CI uses the same)

# Tests are stdlib unittest, not pytest. CI runs with FLASK_CONFIG=test.
FLASK_CONFIG=test uv run python -m unittest discover -v
FLASK_CONFIG=test uv run python -m unittest tests.test_validate_db_json
FLASK_CONFIG=test uv run python -m unittest tests.test_quantity_object_serialization.QuantityObjectCordraSerializationTestCase.<test_name>

# Seed resources + DB (pins: resources.lock.json — repo, tag, URL, content sha256 per source)
sh init.sh --fetch-only                          # fetch + verify into resources/repo/ (needed by some tests)
PYTHON="uv run python" sh init.sh /tmp/miiflask  # seed if needed; --force to re-seed
python scripts/fetch_resources.py update m-layer <tag>   # re-pin: download, verify, rewrite lock entry; then commit
uv run python dbinit_sqldump.py json --json-dir resources/repo/m-layer/source/json \
    --sqlite "$APP_DATA_DIR/miiflask.db" --drop-create \
    --taxonomy-xml resources/repo/measurand-taxonomy/MeasurandTaxonomyCatalog.xml --skip-taxonomy-roundtrip

# Run
APP_DATA_DIR=/tmp/miiflask uv run gunicorn -w 1 wsgi:application    # http://127.0.0.1:8000
docker compose up --build
```

Several tests (`test_validate_db_json`, `test_quantity_object_cordra_db_serialization`) need the pinned data in
`resources/repo/` (git-ignored). They go through `tests/resources.py::require_resources`, which skips locally
and fails when `MIIFLASK_REQUIRE_RESOURCES=1` (set in CI). CI and the Docker build all fetch via
`init.sh --fetch-only`. Never pin data versions or paths anywhere but `resources.lock.json`; code that needs a
resource path reads its `paths` entry (`fetch_resources.py path NAME KEY`, `tests/resources.py::resource_path`). The files directly under `resources/m-layer`,
`resources/measurand-taxonomy` and `resources/kcdb` are older committed snapshots, not what init/tests use.

**Re-seed model** (`docs/deployment.md`): `init.sh <DATA_DIR>` runs on every container start and re-seeds only
when `miiflask.db.pin` differs from the expected stamp (data pins + ORM DDL hash + seeder code hash +
`MIIFLASK_SEED_TOKEN`; see `scripts/seed_stamp.py`). It builds `miiflask.db.new.<pid>`, verifies it, and swaps
it in, keeping `.prev`. Consequences: any change under `miiflask/flask/models/` that alters DDL, or any edit to
`dbinit_sqldump.py` / `miiflask/mappers/`, triggers a production re-seed on deploy. If seeding files move or
are renamed, update `SEEDER_PATHS` in `scripts/seed_stamp.py`.

`requirements.txt` is generated from `uv.lock` (for a legacy Ansible deployment); CI fails if it drifts. After
changing dependencies: `uv lock`, then
`uv export --format requirements-txt --no-hashes --no-dev -o requirements.txt` (the pre-commit hook does this and
adds the header comment). `ruff` is a dev dependency but has no project config.

## Architecture

- **App setup** (`miiflask/flask/app.py`): config is chosen by the `FLASK_CONFIG` env var
  (`production` (default) | `development` | `test`; see `config.py`). Importing `miiflask.flask.app` creates the
  module-level `app` immediately, so `FLASK_CONFIG` must be set *before* the import (tests do
  `os.environ["FLASK_CONFIG"] = "test"` at the top). `create_app(config)` takes the DB URI from the config object
  passed in, but `app.config` comes from `FLASK_CONFIG`. Production DB is `$APP_DATA_DIR/miiflask.db`; test is
  in-memory SQLite. Flask-Admin (`/admin`) is only registered when `ENABLE_ADMIN` is set, and it is off in production.
  `wsgi.py` exposes `application`.
- **DB layer** (`miiflask/flask/db.py`): plain SQLAlchemy 2.0 declarative `Base` (not Flask-SQLAlchemy). A scoped
  session is stored per app in `app.extensions["miiflask"]`; use `get_session()` inside request handlers. There is
  no module-level session. `create_schema(engine)` runs `create_all` and also works outside Flask (init scripts).
- **Models** (`miiflask/flask/models/`): `mlayer.py` (QuantityObject, Aspect, Scale, Unit, System, Dimension,
  Conversion/Cast, Transform, Prefix, Reference), `taxonomy.py` (MeasurandTaxon, Parameter, Discipline,
  ExternalReference), `kcdb.py` (BIPM KCDB CMC data), `model.py` (generic nodes/tags). `schemas.py` holds the
  marshmallow schemas the JSON API uses, plus the hand-written `QuantityObjectSchema`. `models/__init__.py`
  star-imports everything.
- **Blueprints**: `main/` (HTML views, Jinja templates in `flask/templates/`) and `api/` (`/api/...` JSON
  endpoints: aspects, scales, units, systems, measurands, represented quantities). `kcdb/` exists but is not
  registered.
- **Importers** (`miiflask/mappers/`): `mlayer_json_mapper.py` (used for deployment) and `mlayer_sql_dump_mapper.py`
  (for testing and comparing against the SQL dump) both take an `*ImportConfig` dataclass plus the `mlayer` models
  module and write straight to a SQLite path. `taxonomy_mapper_v2.TaxonomyMapper` parses the taxonomy XML into a
  Session (`extractTaxonomy_v2` → `loadTaxonomy` → optional `roundtrip` validation, which can raise
  `ValidationError`). `taxonomy_mapper.py` is the older version.
- **Entry scripts**: `dbinit_sqldump.py` (subcommands `json` | `sql-dump`) is the real DB initializer used by
  `init.sh` and the Docker `entrypoint.sh`, which runs init only if `miiflask.db` is missing. `import_mlayer.py`
  (`sql-dump` | `json` | `both --compare`) is for validating importers and diffing SQL against JSON.
  `dbinit.py`, `dbinit_validate.py` and `dump_schema.py` are stale: they import modules that no longer exist
  (`mlayer_mapper`, `bind_engine`). Everything under `archive/` is historical.
- **Cordra serialization** (`miiflask/flask/serializers/cordra.py`): pure functions (no Flask or DB) that turn
  QuantityObject/transform data into Cordra RepresentedQuantity JSON-LD. They are tested in isolation by
  `test_quantity_object_serialization.py` and against a JSON-imported DB by
  `test_quantity_object_cordra_db_serialization.py`.

## Conventions

- Work in progress toward v0.13.0 (seeding, pinning, endpoint tests) is tracked in `docs/roadmap-v0.13.md`;
  branches follow `<issue#>-<slug>`.

- The app version is `VERSION` in `miiflask/flask/config.py` (bumped by "Bump version" PRs), not
  `pyproject.toml`'s `version`.
- Docker images are published to GHCR on `release/*` branches and `v*` tags (`publish-docker.yml`).
