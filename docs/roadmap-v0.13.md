# Roadmap to v0.13.0

This release hardens the app before the next tag:
- one seeding script,
- pinned, verified seed data,
- tests for every endpoint, so that crawlers following any link never hit a 5xx,
- a deliberate policy for API writes and for KCDB.

Each item below is one GitHub issue and one branch (`<issue#>-<slug>`). Merge them into `main` in this order, then tag `v0.13.0`.

## Decisions

- **Seed data** is pinned by release tag of `NCSLI-MII/m-layer` and `NCSLI-MII/measurand-taxonomy`. The pins live in `resources.lock.json` (repo, tag, URL, and sha256 of file contents rather than tarball bytes), and every collection listed in m-layer's `source/json/manifest.json` is checked as well. JSON (`source/json`) is used for deployment. The SQL dump (`source/sqldump/m_layer.dmp`, taken from the same pinned tarball) is used for comparison and testing.
- **Seeding script:** `dbinit.py` is the only one, with subcommands `json`, `sql-dump` and `compare`. The legacy scripts are removed.
- **KCDB** CMCs are seeded by `dbinit.py --kcdb` from the committed `resources/kcdb` data (the 2024 workshop demo file, revived from the `kcdb_2024` branch), and `init.sh` enables it, so production serves them. (Originally planned as opt-in and off in production; changed in PR 5.) The pages must not fail when KCDB is empty.
- **Cordra PATCH** (`/api/represented_quantity/<a>/<s>/cordra/`) is registered only when `ENABLE_API_WRITES` is set. It is off in production.
- **Re-seeding** is always a complete rebuild, never an in-place update. `init.sh` runs on every start and re-seeds automatically when the database stamp (data pins, schema, seeder code, `MIIFLASK_SEED_TOKEN`) changes. The swap is atomic and keeps `.prev`. See `docs/deployment.md`.

## 1. Pinned resources

- `resources.lock.json` is the single source of the pins: repo, tag, URL, content sha256 and named paths for each source.
  - `sh init.sh --fetch-only` fetches and verifies the resources.
  - `sh init.sh --check` verifies only.
- `scripts/fetch_resources.py` uses only the standard library and does the following:
  - downloads each tarball, extracts it safely into `resources/repo/` and verifies the file checksums;
  - checks every collection in the m-layer `manifest.json`;
  - is idempotent, using a `.pin` file;
  - `update NAME TAG` re-pins a resource (download, verify, rewrite the lock entry), ready to commit;
  - `list`, `stamp` and `path` serve `init.sh` and other consumers.
- Every workflow uses `init.sh --fetch-only` instead of checking out the data repos. Workflows that tracked upstream `main` are pinned, and the `branchs:` typo is fixed.
- Re-seeding: `init.sh <DATA_DIR>` stamps the database (`scripts/seed_stamp.py`), re-seeds atomically when the stamp changes, and supports `--force` and `MIIFLASK_SEED_TOKEN`. `entrypoint.sh` runs it on every start.
- Docker changes:
  - add a `.dockerignore`;
  - fetch the resources in the builder stage, so the first start works offline;
  - drop `wget` from the runtime image;
  - mount the compose volume at `/home/data/mii`, the real `APP_DATA_DIR`;
  - use `FLASK_CONFIG` instead of `FLASK_ENV`.
- Tests that need the resources skip with a clear message when the data is absent. In CI (`MIIFLASK_REQUIRE_RESOURCES=1`) they fail instead.
- `docs/deployment.md` describes the deployment scenarios and gives the Azure App Service guidance.

**Done when:**
- After a fresh clone, `sh init.sh --fetch-only` followed by the test suite passes.
- CI and Docker use the same pins.
- The compose workflow reaches a healthy container.

## 2. One seeding script

- Remove `dbinit.py` (old), `dbinit_validate.py`, `dump_schema.py`, `import_mlayer.py`, `archive/` and `miiflask/mappers/taxonomy_mapper.py`.
- Rename `dbinit_sqldump.py` to `dbinit.py`. Its default paths come from the `paths` entries in `resources.lock.json`. The comparator moves to `miiflask/mappers/compare.py`.
- Move the code duplicated between the JSON and SQL-dump mappers into `miiflask/mappers/common.py`.
- Drop and create the schema once, in `dbinit.py`. The M-Layer mappers no longer drop the taxonomy or KCDB tables.
- `--skip-taxonomy` takes effect, and the script returns a non-zero exit code on failure. Row counts are checked against `manifest.json`.
- Fix the following bugs in `taxonomy_mapper_v2.py`:
  - it decides between file and URL by checking whether the path contains `"resources"`;
  - it fails when the `#comment` is missing;
  - `roundtrip()` can use a stale `dict_`;
  - the `Administrative` row is never added.

- `compare` filters the known source differences (null aspect `AS1`, wildcard scale `SC1018`, columns the JSON source lacks, formatting-only differences); `--no-filter` and `--all-columns` turn the filters off. Validating the upstream sources stays with m-layer's `tools/mlayer_source_auditor.py`.
- `compare.py` is excluded from the seeder fingerprint, so editing it does not trigger a production re-seed.

**Done when:** `dbinit.py json` exits 0 with the counts from the manifest. `compare` against the SQL dump reports no key mismatches except the known JSON gap below. `tests/test_dbinit.py` covers both checks.

**Follow-ups and open questions** (found by `compare`; not fixed in PR 2 so the seeded data is unchanged):
- ~~**JSON gap (affects deployment):** the JSON importer ignores `aspectscales.json`, so aspect–scale pairs without conversions get no QuantityObject.~~ Done in #176: both importers build RepresentedQuantity from `aspect_scale`; `compare` reports no differences.
- ~~SQL importer: does not derive `scale.name`/`symbol`; leaves PostgreSQL COPY backslash escapes; stores `reference.sources` with `{}` braces.~~ Done in #176 (shared name updates in `common.py`, single-pass COPY unescaping, `sources` as JSON lists).
- `update_dimension_systematic_scales` has diverged between the two mappers; reconcile it behind a test. (~~`update_quantity_object_names`~~: shared `common.update_display_names` since #176.)
- ~~Open question: the `prefix` table looks deprecated.~~ Closed in #176: m-layer v2.0.0 has no prefixes; the table is removed.
- The taxonomy roundtrip passes (`--strict`, 0 errors). Enable it in `init.sh` by removing `--skip-taxonomy-roundtrip`.
- `Administrative` is still not persisted, and `TaxonomyMapper.toXml` is broken.

**Follow-ups from #176 (m-layer v2.0.0, quantities):**
- measurand-taxonomy: XSD change (optional `quantity`/`quantityId` on `mtc:mLayer`) and the bulk update generated by `scripts/taxonomy_quantity_migration.py --write-xml`. Then bump the taxonomy pin; `docs/mlayer-taxonomy-coverage.md` should show the references as *linked* and no stale aspect names.
- M-Layer: quantities for gage, differential and hydraulic pressure and the other pressure parameters (the *unresolved* rows of the coverage report).
- measurand-taxonomy: Results and Parameters without `mtc:mLayer` (the *no-reference* rows), and decisions on the *review* rows.
- Attach the coverage report to the GitHub Release on tags (needs a workflow with `contents: write`).
- Relates to #123 and #141 (taxonomy quantity kinds).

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
- Consolidate CI into one workflow, `ci.yml`, replacing `validation.yml`, `validation-pip.yml` and `docker-compose.yml`:
  - `lint`: requirements.txt in sync with uv.lock, ruff error-class rules (undefined names and syntax errors: the bugs this audit found), pip-audit (non-blocking);
  - `test`: the full suite twice, installed from `uv.lock` and from `requirements.txt` (the pip job used to run only three test files);
  - `docker`: compose build, healthy start, smoke test of the main pages, a 404 and admin disabled.
- Add Dependabot for GitHub Actions version bumps.

**Done when:** the crawl tests pass on both the minimal and the full dataset.

## 4. App config and API writes

- `create_app(config=None)` gets a single config source. The app is no longer built at import time, and `wsgi.py` calls `create_app()`.
- Gate the PATCH route on `ENABLE_API_WRITES`. A duplicate `cordra_id` returns 409.
- Fix FK type annotations that say `Mapped[int]` but point at string primary keys, such as `QuantityObject.aspect_id` and `scale_id`.

- Read `SECRET_KEY` from the environment instead of the hardcoded `"secret"`; remove the unused `DemoConfig`.
- Document the configuration, CI jobs and Dependabot pull requests in the README.

- Out of scope: allowing writes in production. That needs authentication and is a separate, larger change after v0.13.0.

**Done when:** under the production config the PATCH route returns 404. Under the test config it returns 200, then 409 for a duplicate.

## 5. KCDB CMCs

- `dbinit.py json|sql-dump --kcdb` runs `KcdbMapper.loadServices()` from the committed `resources/kcdb` files, after the taxonomy step. The default CMC file is the 2024 workshop demo (`kcdb_cmc_physics_em_taxons_workshop_2024_demo.json`), revived from the `kcdb_2024` branch: 15,820 CMCs, 191 tagged with taxa. `init.sh` passes `--kcdb`, so production serves the CMCs.
- CMCs link to taxa by name. Names that match no taxon are reported (`unmatched_measurands`), not fatal. Two names are missing from the taxonomy release: `Source.Voltage.AC` (98 CMCs) and `Measure.Voltage.AC.Sinewave` (1), requested in measurand-taxonomy #277 and #278. Once they are released, bumping the taxonomy pin links them without code changes.
- The re-seed stamp gains a `kcdb` line (hash of `resources/kcdb/*.json`), and `kcdbcmc` must be non-empty for a seed to be accepted.
- Performance:
  - local CMC loading: 94 s down to 31 s (identity-map lookups), same data;
  - CMC list pages: 4.4 s down to 0.5 s (eager-loaded measurands);
  - `/kcdbcmcs/export/json`: 27 s down to 4 s (eager loading), under the 30 s worker timeout.
- Fix the broken `kcdb_mapper.py` paths (`loadQuantities`, `dumpKcdbRefData`; remove the unused `_load_quantity`); log instead of print. Remove the empty `miiflask/flask/kcdb/` package.
- Measurand pages list their linked CMCs.
- The old `resources/m-layer` and `resources/measurand-taxonomy` snapshots are excluded from the Docker image.

**Done when:** after seeding, `/kcdbcmcs/` lists rows, `/kcdbcmcs/export/json` returns valid JSON and measurand pages show their CMCs (`tests/test_kcdb.py`). The full crawl and the Docker smoke test run against the seed with KCDB.

**After v0.13.0:** build current CMC data from the KCDB API (the mapper's API mode) while keeping the links to measurand taxa.

## Release

- Bump `VERSION` in `miiflask/flask/config.py` and make `pyproject.toml` match it.
- Update `README.md` and `CLAUDE.md`.
- Tag `v0.13.0`, which triggers the GHCR publish.

## After v0.13.0

Notes for the next developments; not yet scheduled as issues. Superseded by `docs/roadmap-v0.15.md`, which says where each item went.

- **Internal production mode with admin.** A reliable production-grade configuration with the admin interface on, for internal deployment. Likely a config in `CONFIG_MAP` (production settings plus `ENABLE_ADMIN`) selected by setting `FLASK_CONFIG` in the service definition (systemd unit, Ansible, compose). The public Azure deployment keeps admin off.
- **Built-in editors on the Azure deployment.** Admin was enabled partly because it gave editing for free. Instead, extend built-in editors (like the measurand editor) to create new entities without writing to the database: the output is used only for submissions on GitHub (for example taxon requests to measurand-taxonomy). Production stays read-only.
- **KCDB from the API.** Build current CMC data from the KCDB API (the mapper's API mode) while keeping the links to measurand taxa.
- **Taxonomy pin bump.** When measurand-taxonomy #277 (`Source.Voltage.AC`) and #278 (`Measure.Voltage.AC.Sinewave`) are released, bump the pin (`scripts/fetch_resources.py --update`) and update the linked-CMC counts in `tests/test_kcdb.py`.
- **Writes in production.** Any production write path (the Cordra PATCH, editors that save) needs authentication first.
- **Upstream:** the measurand-taxonomy issue templates reference labels that do not exist (`feature`, `taxon`, `property`).
- **Known seeding gap:** the JSON importer ignores `aspectscales.json`, so aspect-scale pairs without conversions get no QuantityObject (`tests/test_dbinit.py`).
