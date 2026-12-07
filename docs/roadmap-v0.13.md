# Roadmap to v0.13.0

This release hardens the app before the next tag:
- one seeding script,
- pinned, verified seed data,
- tests for every endpoint, so that crawlers following any link never hit a 5xx,
- a deliberate policy for API writes and for KCDB.

Each item below is one GitHub issue and one branch (`<issue#>-<slug>`). Merge them into `main` in this order, then tag `v0.13.0`.

## Decisions

- **Seed data** is pinned by release tag of `NCSLI-MII/m-layer` and `NCSLI-MII/measurand-taxonomy`. The pins are verified by the tarball sha256 and by m-layer's `source/json/manifest.json`. JSON (`source/json`) is used for deployment. The SQL dump (`source/sqldump/m_layer.dmp`, taken from the same pinned tarball) is used for comparison and testing.
- **Seeding script:** `dbinit.py` is the only one, with subcommands `json`, `sql-dump` and `compare`. The legacy scripts are removed.
- **KCDB** is deferred. It becomes an opt-in `dbinit.py --kcdb` step that loads the committed `resources/kcdb` data. The pages must not fail when KCDB is empty.
- **Cordra PATCH** (`/api/represented_quantity/<a>/<s>/cordra/`) is registered only when `ENABLE_API_WRITES` is set. It is off in production.

## 1. Pinned resources

- `resources.lock.json` holds the repo, tag, tarball URL and sha256 for each source.
- `scripts/fetch_resources.py` uses only the standard library and does the following:
  - downloads each tarball, verifies it and extracts it into `resources/repo/`;
  - checks the m-layer `manifest.json`;
  - is idempotent, using a stamp file;
  - `--check` only verifies;
  - `--update <name> <tag>` bumps a pin.
- `init.sh` and every workflow use the fetch script instead of `wget` or `actions/checkout` of the data repos. Workflows that currently track upstream `main` are pinned, and the `branchs:` typo is fixed.
- Docker changes:
  - add a `.dockerignore`;
  - fetch the resources in the builder stage, so the first start works offline;
  - mount the compose volume at `/home/data/mii`, the real `APP_DATA_DIR`;
  - use `FLASK_CONFIG` instead of `FLASK_ENV`.
- Tests that need the resources skip with a clear message when the data is absent. In CI (`MIIFLASK_REQUIRE_RESOURCES=1`) they fail instead.

**Done when:** after a fresh clone, `python scripts/fetch_resources.py` followed by the test suite passes. The CI and Docker builds use the same pins.

## 2. One seeding script

- Remove `dbinit.py` (old), `dbinit_validate.py`, `dump_schema.py`, `import_mlayer.py`, `archive/` and `miiflask/mappers/taxonomy_mapper.py`.
- Rename `dbinit_sqldump.py` to `dbinit.py`. Its default paths come from the lock file. The comparator moves to `miiflask/mappers/compare.py`.
- Move the code duplicated between the JSON and SQL-dump mappers into `miiflask/mappers/common.py`.
- Drop and create the schema once, in `dbinit.py`. The M-Layer mappers no longer drop the taxonomy or KCDB tables.
- `--skip-taxonomy` takes effect, and the script returns a non-zero exit code on failure. Row counts are checked against `manifest.json`.
- Fix the following bugs in `taxonomy_mapper_v2.py`:
  - it decides between file and URL by checking whether the path contains `"resources"`;
  - it fails when the `#comment` is missing;
  - `roundtrip()` can use a stale `dict_`;
  - the `Administrative` row is never added.

**Done when:** `dbinit.py json` exits 0 with the counts from the manifest. `compare` against the SQL dump reports no key mismatches. `tests/test_dbinit.py` covers both checks.

## 3. Endpoint tests and route fixes

- Add `tests/fixtures.py::seed_minimal()`, a small consistent dataset. It includes a taxon without a result aspect and a scale whose conversion target has a unit.
- Add a test for every route on the `main` and `api` blueprints: 200 for a valid id, 404 for an unknown id, and the JSON shape for `/api/*`.
- Add `tests/test_crawl.py`, which runs two checks:
  - GET every rule in `app.url_map`, then follow every same-origin `href` and assert there is no 5xx or 404;
  - repeat the crawl against the full pinned seed database.
- Fix what the audit found:
  - missing `abort` import;
  - `get_sesion` typo in the KCDB export;
  - `measurand.aspect` and `scale.unit` used without a None check;
  - `Reference` used where `ExternalReference` is meant in the editor;
  - undefined `Measurand` in `/model/relations`;
  - templates still using `reference` where the model now has `sources`;
  - hardcoded links without trailing slashes;
  - `string` converters on integer primary keys;
  - read-only routes that accept POST.
- Fix the admin views: the CMCView action, the stale `ScaleView` columns and the dead views.
- Add 404/500 error handlers and a `robots.txt`.

**Done when:** the crawl tests pass on both the minimal and the full dataset.

## 4. App config and API writes

- `create_app(config=None)` gets a single config source. The app is no longer built at import time, and `wsgi.py` calls `create_app()`.
- Gate the PATCH route on `ENABLE_API_WRITES`. A duplicate `cordra_id` returns 409.
- Fix FK type annotations that say `Mapped[int]` but point at string primary keys, such as `QuantityObject.aspect_id` and `scale_id`.

**Done when:** under the production config the PATCH route returns 404. Under the test config it returns 200, then 409 for a duplicate.

## 5. KCDB opt-in

- `dbinit.py --kcdb` runs `KcdbMapper.loadServices()` from the local files, after the taxonomy step.
- Fix or remove the broken `kcdb_mapper.py` paths, and remove the empty `miiflask/flask/kcdb/` package.

**Done when:** after seeding with `--kcdb`, `/kcdbcmcs/` lists rows and `/kcdbcmcs/export/json` returns valid JSON.

## Release

- Bump `VERSION` in `miiflask/flask/config.py` and make `pyproject.toml` match it.
- Update `README.md` and `CLAUDE.md`.
- Tag `v0.13.0`, which triggers the GHCR publish.
