# measurand-flask-app

Flask application for browsing and managing MII measurand, quantity, unit, scale, and taxonomy metadata.

The application database is a SQLite database named:

```text
miiflask.db
```

The application expects this database to be located under the directory specified by the environment variable:

```text
APP_DATA_DIR
```
For example, if:

```bash
export APP_DATA_DIR=/tmp/miiflask
```
then the application will expect the database at:
`/tmp/miiflask/miiflask.db`

The database can be initialized from local or downloaded M-Layer and measurand-taxonomy data sources. The preferred deployment path uses M-Layer JSON data so the deployed database stays aligned with the official API-style data source.

## Getting started locally

To run the application locally:
- Clone this repository.
- Create a Python 3.12 environment.
- Install dependencies.
- Set `APP_DATA_DIR`.
- Initialize the SQLite database.
- Run the Flask application using gunicorn or flask run.

A typical local setup uses a writable data directory such as:

`/tmp/miiflask`

or a project-local directory such as:


`./instance-data`

### Python environment setup
Option 1: Python virtual environment
Ensure Python 3.12 is installed.

```bash
python3.12 -m venv venv --upgrade-deps
source venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
```

### Setting APP_DATA_DIR

The Flask application uses APP_DATA_DIR to locate the SQLite database.
Set it before initializing or running the application:

```bash
export APP_DATA_DIR=/tmp/miiflask
mkdir -p "$APP_DATA_DIR"
```

The expected database file is:
`$APP_DATA_DIR/miiflask.db`

For example:

`ls -la "$APP_DATA_DIR"`

should eventually show: `miiflask.db`

after database initialization.
If you use a project-local data directory:

```bash
export APP_DATA_DIR="$PWD/instance-data"
mkdir -p "$APP_DATA_DIR"
```

### Initializing the database with init.sh
`init.sh` fetches the MII measurand taxonomy and M-Layer data versions pinned in `resources.lock.json`, verifies them into `resources/repo/`, then seeds the SQLite database. It is safe to run on every start: it re-seeds only when the database is missing or was built from different pins, models or seeding code. See [docs/deployment.md](docs/deployment.md) for the deployment scenarios and Azure guidance.

```bash
sh init.sh <PATH>              # seed PATH/miiflask.db if needed (relative paths are fine)
sh init.sh <PATH> --force      # re-seed regardless
sh init.sh --fetch-only        # fetch and verify resources only
sh init.sh --check             # verify resources already present, never download
PYTHON="uv run python" sh init.sh /tmp/miiflask   # use the uv environment
```

For example, `sh init.sh /tmp/miiflask` creates `/tmp/miiflask/miiflask.db`, plus a stamp `/tmp/miiflask/miiflask.db.pin` recording what the database was built from.

`init.sh` seeds through `dbinit.py json` (see [Seeding with dbinit.py](#seeding-with-dbinitpy)).

### Running the Flask application locally
After the database has been initialized, ensure APP_DATA_DIR points to the directory containing miiflask.db.
Example:

```bash
export APP_DATA_DIR=/tmp/miiflask
```

Then run the application.
Using Gunicorn

```bash
gunicorn -w 1 wsgi:application
```

Then open: `http://127.0.0.1:8000`. The administration view (`/admin`) is only available with `FLASK_CONFIG=development` or `test`.

#### Configuration

`wsgi.py` calls `create_app()`, which takes its whole configuration from one class chosen by `FLASK_CONFIG` (`miiflask/flask/config.py`). Code and tests can pass a name or a config class instead: `create_app("test")`, `create_app(TestingConfig)`.

| Setting | production (default) | development | test |
|---|---|---|---|
| Database | `$APP_DATA_DIR/miiflask.db` | `/tmp/miiflask/miiflask.db` | in memory |
| Admin (`/admin`) | off | on | on |
| API writes (`ENABLE_API_WRITES`: `PATCH /api/represented_quantity/<aspect>/<scale>/cordra/`, `PATCH /api/quantity/<id>/cordra/`) | off (404) | on | on |

Environment variables:
- `FLASK_CONFIG`: `production` | `development` | `test`.
- `APP_DATA_DIR`: directory holding `miiflask.db` (production).
- `SECRET_KEY`: signs the session cookie (flash messages, form CSRF tokens). If unset, a random key is generated at each start, which only means sessions do not survive a restart.

### Seeding with dbinit.py

`dbinit.py` is the only seeding script. Source paths default to the pinned copies declared in `resources.lock.json`, so after `sh init.sh --fetch-only` no path options are needed:

```bash
uv run python dbinit.py json     --sqlite ./instance-data/miiflask.db --drop-create   # deployment path
uv run python dbinit.py sql-dump --sqlite /tmp/mlayer_sql.db          --drop-create   # testing / comparison
```

Each run prepares the schema once, imports M-Layer, checks the JSON row counts against m-layer's `manifest.json`, imports the measurand taxonomy and checks a roundtrip of it. It exits non-zero on any failure.

| Option | Effect |
|---|---|
| `--drop-create` | drop all tables first |
| `--strict` | fail on missing collections, unresolved references and taxonomy roundtrip errors |
| `--skip-taxonomy` | import M-Layer only |
| `--skip-taxonomy-roundtrip` | skip the roundtrip check (init.sh uses this) |
| `--json-dir`, `--dump`, `--taxonomy-xml` | use local copies instead of the pinned resources |
| `--kcdb` | also load the KCDB CMCs (init.sh does); `--kcdb-dir`, `--kcdb-cmc-data` choose the files |

Deployment uses the JSON path, which follows the official API-style data. The SQL dump from the same m-layer tag is for testing and comparison.

**KCDB CMCs:** `--kcdb` loads the BIPM KCDB reference data and calibration and measurement capabilities (CMCs) from the files committed in `resources/kcdb`. `init.sh` passes it, so the deployed app includes them. The default CMC file is the 2024 workshop demo: 15,820 physics CMCs, some of the EM CMCs tagged with measurand taxa. CMCs are linked to taxa by name, so the taxonomy is loaded first. Measurand pages list their CMCs, and the `/kcdbcmcs/` pages list CMCs with their measurands. The step takes about 30 s.

Taxon names in the CMC file that are not in the pinned taxonomy are reported, and those CMCs are left unlinked. Currently that is `Source.Voltage.AC` (98 CMCs) and `Measure.Voltage.AC.Sinewave` (1), requested in measurand-taxonomy [#277](https://github.com/NCSLI-MII/measurand-taxonomy/issues/277) and [#278](https://github.com/NCSLI-MII/measurand-taxonomy/issues/278). Once a taxonomy release includes them, bumping the pin links them; no code changes are needed.

The `resources/kcdb` files are committed (not in `resources.lock.json`). A changed file changes the database stamp, so the next deploy re-seeds.

**Comparing the two import paths:**

```bash
uv run python dbinit.py json     --sqlite /tmp/mlayer_json.db --drop-create
uv run python dbinit.py sql-dump --sqlite /tmp/mlayer_sql.db  --drop-create
uv run python dbinit.py compare  --sql-sqlite /tmp/mlayer_sql.db --json-sqlite /tmp/mlayer_json.db
```

By default the comparison removes differences that are known and expected:
- the null aspect `AS1` and wildcard scale `SC1018`, which the JSON/API source does not have (`--no-filter` keeps them);
- columns the JSON source does not carry, such as `ml_name` (`--all-columns` compares them);
- formatting-only differences in `sources`, conversion `parameters`, and `''` vs `NULL`.

Anything it reports is a real difference between the importers. `--fail-on-mismatch` exits 1 if there are any. Validating the upstream sources themselves is done by m-layer's `tools/mlayer_source_auditor.py`.

### Updating data sources for deployment

The deployment data source versions are pinned in [`resources.lock.json`](resources.lock.json). Local runs, CI and the Docker build all use it:

| Resource | Repository | Used for |
|---|---|---|
| `measurand-taxonomy` | `NCSLI-MII/measurand-taxonomy` | `MeasurandTaxonomyCatalog.xml` |
| `m-layer` | `NCSLI-MII/m-layer` | `source/json` (deployment), `source/sqldump/m_layer.dmp` (testing and comparison) |

Each entry records the tag, tarball URL and sha256 checksums of the key files. To move a resource to a new tag, run `update`, check, and commit the lock file (full steps in [docs/deployment.md](docs/deployment.md#releasing-new-data-scenario-2)):

```bash
python scripts/fetch_resources.py update m-layer v1.2.0   # downloads, verifies, rewrites the lock entry
python scripts/fetch_resources.py list                    # show current pins
```

Deploying an image with new pins re-seeds automatically. Deployment uses the M-Layer JSON data; the SQL dump from the same tag is for testing and comparison.

Recommended local verification after updating the pins:

```bash
sh init.sh --fetch-only            # verifies every collection in m-layer's manifest.json
uv run python -m unittest discover
sh init.sh ./instance-data --force
```
Set the application data directory:

```bash
export APP_DATA_DIR="$PWD/instance-data"
```

Confirm the database exists:

```bash
ls -la "$APP_DATA_DIR/miiflask.db"
```
Run the application:

```bash
gunicorn -w 1 wsgi
```
Open

`http://127.0.0.1:8000`

Recommended checks:

- the application starts without database errors;
- taxonomy pages load;
- quantity, unit, scale, and aspect views load;
- expected measurand taxons are present;
- expected M-Layer aspects and scales are present;
- administration views load if enabled.

## Running with Docker
The image contains the pinned seed resources, so the first start seeds the database without network access. The database lives in `APP_DATA_DIR` (default `/home/data/mii`); mount persistent storage there.

```bash
docker pull ghcr.io/ncsli-mii/measurand-flask-app:<tag>
docker volume create sqlite_data
docker run -it -p 8000:8000 -v sqlite_data:/home/data/mii ghcr.io/ncsli-mii/measurand-flask-app:<tag>
```

Then open http://127.0.0.1:8000. With Docker Compose: `docker compose up --build`.

Azure App Service settings, re-seeding (`MIIFLASK_SEED_TOKEN`) and the deployment scenarios are described in [docs/deployment.md](docs/deployment.md).

## Development
Developing the application now relies on uv to improve depenency requirements. 
The commands related to the application can executed using `uv run python ...`

### Testing
The suite needs the pinned seed resources (`sh init.sh --fetch-only`); tests that need them skip locally when they are missing and fail in CI.

| Tests | Covers |
|---|---|
| `test_routes_main`, `test_routes_api`, `test_admin` | every page and endpoint on a small dataset (`tests/fixtures.py`); under a second |
| `test_crawl` | every route, then every link, must return 200: on the small dataset and on the full seeded database |
| `test_dbinit` | seeding (`dbinit.py json`/`sql-dump`/`compare`) |
| `test_app` | app factory, config selection, API writes off in production |

When you add a route, add its URL parameters to `IDS` in `tests/fixtures.py`, or `test_crawl` fails.

```bash
uv run python -m unittest discover
mkdir /tmp/mlayer
export APP_DATA_DIR=/tmp/mlayer
uv run sh init.sh $APP_DATA_DIR
uv run python -c "
from sqlalchemy import create_engine, text
e = create_engine('sqlite:////tmp/mlayer/miiflask.db')
with e.connect() as c:
    tables = c.execute(text(\"SELECT name FROM sqlite_master WHERE type='table'\")).all()
    print(tables)
"
uv run python -m unittest discover 2>&1 | grep -i warning
uv run gunicorn --bind 0.0.0.0:8081 -w 1 wsgi
uv run python -c "
import os; os.environ['FLASK_CONFIG']='test'
from miiflask.flask.config import TestingConfig
from miiflask.flask.app import create_app
a = create_app(TestingConfig)
b = create_app(TestingConfig)
sf_a = a.extensions['miiflask']['session_factory']
sf_b = b.extensions['miiflask']['session_factory']
print('Isolated:', sf_a is not sf_b)
"
```

### Updating
```bash
git status
git diff

# Confirm lock is current
uv lock 

# Venv matches lock exactly
uv sync --all-groups

# Regenerate the legacy requirements for ansible
uv export --format requirements-txt --no-hashes --no-dev -o requirements.txt

# Test before CI
uv run python -m unittest discover

#End to end testing
# End-to-end: init script + app boot
rm -rf /tmp/miiflask-scratch && mkdir -p /tmp/miiflask-scratch
PYTHON="uv run python" sh init.sh /tmp/miiflask-scratch

# Smoke-test the Flask app starts
APP_DATA_DIR=/tmp/miiflask-scratch FLASK_CONFIG=production \
  uv run python -c "from wsgi import application; print('OK')"


# Security audit
uv run pip-audit
find . -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null
uv run pre-commit run --all-files


git commit -m "chore(deps): migrate to uv + refactor for testability ..."
git push -u origin feature/uv-migration
```

## Continuous integration

`.github/workflows/ci.yml` runs on every pull request and on pushes to `main`. Its jobs run in parallel:

| Job | What it checks |
|---|---|
| Lint and lock checks | `requirements.txt` matches `uv.lock`; `docs/schema.dbml` matches the models; `ruff` error-class rules (undefined names, syntax errors); `pip-audit` (reported, not yet blocking) |
| Tests (uv), Tests (pip) | the full test suite, installed from `uv.lock` and from `requirements.txt`, including that `docs/mlayer-taxonomy-coverage.*` match the pinned data; the uv job posts the coverage summary on the run page |
| Docker compose smoke test | the image builds, the container seeds and becomes healthy, and the main pages, a 404 and the disabled `/admin/` respond as expected |

Run the lint locally with `uv run ruff check --isolated --select E9,F63,F7,F82,F811 .`.

### Database schema (DBML)

`docs/schema.dbml` describes the database schema in [DBML](https://dbml.dbdiagram.io/) (paste it into
dbdiagram.io to view the diagram). It is generated, not edited: `scripts/gen_dbml.sh` builds an empty SQLite
database from the SQLAlchemy models (`scripts/build_schema_db.py`) and introspects it with
[dbml-tools](https://github.com/mevdschee/dbml-tools). After changing anything under `miiflask/flask/models/`,
regenerate and commit it; CI fails otherwise.

```bash
go install github.com/mevdschee/dbml-tools@7d3da4004bfb5eda418cd0275fbfc1c841f5a743   # once (Go toolchain)
scripts/gen_dbml.sh                       # writes docs/schema.dbml
```

SQLite keeps no table or column comments, so the DBML has no notes; descriptions live in the models
(`comment=`, `doc=`) and in the `/model/...` diagram pages.

### M-Layer and taxonomy coverage

`docs/mlayer-taxonomy-coverage.md` reports, for the pinned m-layer and measurand-taxonomy data, how far each
taxon's Result and Parameters reference an M-Layer aspect and quantity, and where the gaps are: quantities
M-Layer does not have yet, mappings the taxonomy has not applied, references to review, Results and quantity
Parameters without an M-Layer reference, stale aspect names, and M-Layer aspects without quantities. Parameters
with neither a `uom:Quantity` nor an M-Layer reference (options such as Type or Port) are counted as "not a
quantity", which is allowed. Coverage is complete when every finding but "linked" and "not a quantity" is 0. `docs/mlayer-taxonomy-coverage.csv` has one row per Result/Parameter.

Both files are generated by `scripts/taxonomy_quantity_migration.py`, which also writes the migrated taxonomy
catalog (`quantity`/`quantityId` on each `mtc:mLayer`) for measurand-taxonomy. Regenerate and commit them after
bumping either pin or changing the rules (`scripts/taxonomy_quantity_overrides.json`); the test suite fails
otherwise, and CI posts the generated summary on the run page.

```bash
uv run python scripts/taxonomy_quantity_migration.py --report-dir docs
uv run python scripts/taxonomy_quantity_migration.py --write-xml /tmp/MeasurandTaxonomyCatalog.xml
```

`.github/workflows/publish-docker.yml` builds and publishes the image to GHCR on `release/*` branches and `v*` tags (see below). It does not run in pull requests.

### Dependabot pull requests

`.github/dependabot.yml` has GitHub check weekly for new versions of the actions used in the workflows. When there are any, Dependabot opens one pull request (branch `dependabot/github_actions/...`) that bumps them. This is separate from CI, but CI runs on that pull request like any other.

- **To accept:** review the version changes and merge. Dependabot deletes its branch after the merge.
- **To decline:** close the pull request. Dependabot deletes the branch and does not propose those versions again. Comment `@dependabot ignore this major version` (or `minor`, or `dependency`) for finer control; `@dependabot rebase` refreshes a stale pull request.
- **Caveat:** CI on the pull request exercises `ci.yml` only. Changes to `publish-docker.yml` are first used at the next release branch or tag; watch that run.

Python dependencies are not covered by Dependabot. Update them with `uv lock --upgrade` (see Updating above).

## Creating a release
Use the following process to create a new application release (example: 0.14.0).

1. Ensure all development branches are merged into main.
2. Create a release branch from main.

```bash
git checkout main
git pull
git checkout -b release/0.14.0
```

3. Set the version in `miiflask/flask/config.py` (`VERSION`) and the same value in `pyproject.toml`, then refresh the lock file:

```sh
uv lock
```

4. Check that `resources.lock.json` pins the data versions to deploy. Pin bumps are merged from a development branch beforehand (see "Updating data sources for deployment").

5. Run the tests.

```sh
FLASK_CONFIG=test uv run python -m unittest discover
```

6. Run a clean local initialization into a scratch directory.

```sh
uv run sh init.sh /tmp/mii-v0.14.0 --force
```

7. Run the application locally with the production config and smoke test it.

```bash
APP_DATA_DIR=/tmp/mii-v0.14.0 FLASK_CONFIG=production uv run gunicorn -w 1 wsgi:application
```

8. Commit the release changes.

```sh
git add miiflask/flask/config.py pyproject.toml uv.lock README.md
git commit -m "Prepare release 0.14.0"
```

9. Push the release branch and merge it into main through a pull request (CI runs on it). Pushing a `release/*` branch also publishes a Docker image.

10. For the release notes, copy the Summary table of `docs/mlayer-taxonomy-coverage.md` (M-Layer and taxonomy coverage for the pinned data; see "M-Layer and taxonomy coverage").

11. Tag the merged commit on main and push the tag. The `v*` tag triggers the Docker build and publish workflow.

```sh
git checkout main
git pull
git tag v0.14.0
git push origin v0.14.0
```

12. Deploy to Azure and locally.

## Troubleshooting
Database file is missing
Confirm APP_DATA_DIR is set:

`echo "$APP_DATA_DIR"`

Confirm the database exists:


`ls -la "$APP_DATA_DIR/miiflask.db"`
If it does not exist, rerun initialization:


`sh init.sh "$APP_DATA_DIR"`

or seed manually (source paths default to the pinned resources):

```bash
uv run python dbinit.py json --sqlite "$APP_DATA_DIR/miiflask.db" --drop-create
```

Application is using the wrong database
The database path is determined by APP_DATA_DIR and the fixed database file name miiflask.db.
Check:

```
echo "$APP_DATA_DIR"
ls -la "$APP_DATA_DIR"
```

Restart the Flask application after changing APP_DATA_DIR.
Seeding fails because source files are missing
`dbinit.py` reads the pinned copies under `resources/repo/`. Fetch and verify them:

```bash
sh init.sh --fetch-only
python scripts/fetch_resources.py check
```

Seeding fails on a row count mismatch
`dbinit.py json` checks imported rows against m-layer's `manifest.json`. A mismatch means the importer dropped or duplicated rows; rerun with `--log-level DEBUG` and `--strict` to see which.

SQL dump testing produces different results from JSON
Seed both and compare (see [Seeding with dbinit.py](#seeding-with-dbinitpy)). Review the logged table counts, key mismatches, and field mismatches.

Reinitialize from scratch

```
sh init.sh "$APP_DATA_DIR" --force   # previous database kept as miiflask.db.prev
```

Notes:

- `init.sh` fetches the pinned `measurand-taxonomy` and `m-layer` releases, verifies them, then runs `dbinit.py json`.
- Deployment uses the JSON data. The SQL dump import is for testing and comparing the importers.


![Schema](./taxonomyschema.png)

## Copyright and License

Copyright © 2023 by NCSL International. All rights reserved

Copyright © 2023 [Ryan Mackenzie White](mailto:ryan.white@nrc-cnrc.gc.ca)

Distributed under terms of the Copyright © 2023 National Research Council Canada. 

Shield: [![CC BY-SA 4.0][cc-by-sa-shield]][cc-by-sa]

This work is licensed under a
[Creative Commons Attribution-ShareAlike 4.0 International License][cc-by-sa].

[![CC BY-SA 4.0][cc-by-sa-image]][cc-by-sa]

[cc-by-sa]: http://creativecommons.org/licenses/by-sa/4.0/
[cc-by-sa-image]: https://licensebuttons.net/l/by-sa/4.0/88x31.png
[cc-by-sa-shield]: https://img.shields.io/badge/License-CC%20BY--SA%204.0-lightgrey.svg
