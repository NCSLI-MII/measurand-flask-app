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
FLASK_CONFIG=test uv run python -m unittest tests.test_dbinit
FLASK_CONFIG=test uv run python -m unittest tests.test_routes_main tests.test_routes_api tests.test_admin   # fast, minimal data
uv run ruff check --isolated --select E9,F63,F7,F82,F811 .   # the CI lint (error-class rules only)
FLASK_CONFIG=test uv run python -m unittest tests.test_quantity_object_serialization.QuantityObjectCordraSerializationTestCase.<test_name>

# Seed resources + DB (pins: resources.lock.json — repo, tag, URL, content sha256 per source)
sh init.sh --fetch-only                          # fetch + verify into resources/repo/ (needed by some tests)
PYTHON="uv run python" sh init.sh /tmp/miiflask  # seed if needed; --force to re-seed
python scripts/fetch_resources.py update m-layer <tag>   # re-pin: download, verify, rewrite lock entry; then commit
uv run python dbinit.py json --sqlite "$APP_DATA_DIR/miiflask.db" --drop-create   # source paths default to the lock
uv run python dbinit.py sql-dump --sqlite /tmp/sql.db --drop-create
uv run python dbinit.py compare --sql-sqlite /tmp/sql.db --json-sqlite /tmp/json.db   # --no-filter, --all-columns

# Run
APP_DATA_DIR=/tmp/miiflask uv run gunicorn -w 1 wsgi:application    # http://127.0.0.1:8000
docker compose up --build
```

Several tests (`test_dbinit`, `test_quantity_object_cordra_db_serialization`) need the pinned data in
`resources/repo/` (git-ignored). They go through `tests/resources.py::require_resources`, which skips locally
and fails when `MIIFLASK_REQUIRE_RESOURCES=1` (set in CI). CI and the Docker build all fetch via
`init.sh --fetch-only`. Never pin data versions or paths anywhere but `resources.lock.json`; code that needs a
resource path reads its `paths` entry (`fetch_resources.py path NAME KEY`, `miiflask/seed_resources.py::resource_path`). The files directly under `resources/m-layer`,
`resources/measurand-taxonomy` and `resources/kcdb` are older committed snapshots, not what init/tests use.

**Re-seed model** (`docs/deployment.md`): `init.sh <DATA_DIR>` runs on every container start and re-seeds only
when `miiflask.db.pin` differs from the expected stamp (data pins + ORM DDL hash + seeder code hash +
`MIIFLASK_SEED_TOKEN`; see `scripts/seed_stamp.py`). It builds `miiflask.db.new.<pid>`, verifies it, and swaps
it in, keeping `.prev`. Consequences: any change under `miiflask/flask/models/` that alters DDL, or any edit to
`dbinit.py` / `miiflask/mappers/` (except `compare.py`) or `resources/kcdb/*.json`, triggers a production re-seed on
deploy. If seeding
files move or are renamed, update `SEEDER_PATHS` / `SEEDER_EXCLUDE` in `scripts/seed_stamp.py`.

`requirements.txt` is generated from `uv.lock` (for a legacy Ansible deployment); CI fails if it drifts. After
changing dependencies: `uv lock`, then
`uv export --format requirements-txt --no-hashes --no-dev -o requirements.txt` (the pre-commit hook does this and
adds the header comment). `ruff` is a dev dependency with no project config; CI runs it with `--isolated` and
error-class rules only.

`docs/schema.dbml` is generated from the models by `scripts/gen_dbml.sh` (empty SQLite DB via
`scripts/build_schema_db.py`, introspected by `dbml-tools todbml --normalize`; needs Go and
`go install github.com/mevdschee/dbml-tools@7d3da4004bfb5eda418cd0275fbfc1c841f5a743`). Regenerate and commit it after
any model change; CI fails if it drifts.

**CI** is one workflow, `.github/workflows/ci.yml`: `lint` (lock/requirements sync, DBML sync, ruff errors, pip-audit),
`test` (full suite twice: `uv sync --locked` and `pip install -r requirements.txt`), `docker` (compose build, healthy
start, page smoke test). `publish-docker.yml` publishes to GHCR. Dependabot bumps action versions weekly.

**Endpoint tests**: `tests/fixtures.py` has `make_app()` (Jinja `StrictUndefined`, so a template using a removed model
attribute fails) and `seed_minimal()` (includes a taxon without a result aspect, a scale without a unit, and a
conversion whose destination has no QuantityObject). `tests/test_crawl.py` requests every `main`/`api` GET rule with
parameters from `fixtures.IDS` (a new route needs its parameter added there) and follows every link, requiring 200
(no redirects) on the minimal data and on the full seeded DB. `tests/seeded.py` seeds the full databases once per run.

## Architecture

- **App setup** (`miiflask/flask/app.py`): `create_app(config=None)` takes a config class/object, a name
  (`production` | `development` | `test`), or `None` for `$FLASK_CONFIG` (default `production`); `CONFIG_MAP` is in
  `config.py`. That config is the single source for `app.config`, including the DB URI. Nothing is built at import
  time; `wsgi.py` does `application = create_app()`. Production DB is `$APP_DATA_DIR/miiflask.db`; test is in-memory.
  Flask-Admin (`/admin`) is registered only with `ENABLE_ADMIN` and the `api_writes` blueprint (PATCH
  `.../cordra/`, 409 on a duplicate `cordra_id`) only with `ENABLE_API_WRITES`; both are off in production.
  `SECRET_KEY` comes from the environment (random per process if unset).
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
  module and write straight to a SQLite path. Shared code (model registry, engine/pragmas, coercers, the AS1/SC1018
  source filter) lives in `common.py`. `taxonomy_mapper_v2.TaxonomyMapper` parses the taxonomy XML into a Session
  (`extractTaxonomy_v2` → `loadTaxonomy` → optional `roundtrip` validation, which raises `ValidationError`).
  `compare.py` diffs a SQL-dump DB against a JSON DB, filtering known differences.
- **Seeding** (`dbinit.py`, the only seeding script; `init.sh` calls `dbinit.py json`): subcommands `json` |
  `sql-dump` | `compare`. It creates the whole schema once (mappers run with `drop_create=False`), imports M-Layer,
  checks JSON row counts against m-layer's `manifest.json`, then loads the taxonomy. Exits 1 on failure (`SeedError`).
  Default source paths come from `miiflask/seed_resources.py` (reads `resources.lock.json`).
  `--kcdb` (passed by `init.sh`, so production has the CMCs) then runs `KcdbMapper.loadServices()` on the committed
  `resources/kcdb` files (default CMC file: the 2024 workshop demo), linking CMCs to taxa by name and reporting
  unmatched names (`mapper.unmatched_measurands`). Those files are outside the lock; `seed_stamp.py` adds a `kcdb`
  stamp line hashing them.
- **Cordra serialization** (`miiflask/flask/serializers/cordra.py`): pure functions (no Flask or DB) that turn
  QuantityObject/transform data into Cordra RepresentedQuantity JSON-LD. They are tested in isolation by
  `test_quantity_object_serialization.py` and against a JSON-imported DB by
  `test_quantity_object_cordra_db_serialization.py`.

## Conventions

- The v0.13.0 work (pinning, seeding, endpoint tests, config, KCDB) and the planned follow-ups are in
  `docs/roadmap-v0.13.md`; branches follow `<issue#>-<slug>`.
- The app version is `VERSION` in `miiflask/flask/config.py`; keep `pyproject.toml`'s `version` equal to it
  (then `uv lock`). Releases follow the README's "Creating a release".
- Docker images are published to GHCR on `release/*` branches and `v*` tags (`publish-docker.yml`).
