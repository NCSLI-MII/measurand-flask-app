# Deployment and data re-seeding

The app serves a read-mostly SQLite database, `$APP_DATA_DIR/miiflask.db`. It is built from two pinned sources:

- the MII measurand taxonomy (`NCSLI-MII/measurand-taxonomy`);
- the M-Layer JSON collections and SQL dump (`NCSLI-MII/m-layer`).

Data is never updated in place. Each change of data is a complete re-seed from the pinned sources.

The pins live in [`resources.lock.json`](../resources.lock.json). Each source has an entry with its repo, tag, tarball URL and sha256 checksums of the key files. `scripts/fetch_resources.py` fetches, verifies and updates them; local runs, CI and the Docker build all go through it, by way of `init.sh`.

The same `init.sh` handles both deployment modes:

| Mode | How `init.sh` runs |
|---|---|
| Container (GHCR image on Azure App Service, or `docker compose`) | `entrypoint.sh` runs `init.sh "$APP_DATA_DIR"` on every start, then starts gunicorn |
| Service (Ansible, `requirements.txt`) | The deploy runs `sh init.sh "$APP_DATA_DIR"`, then (re)starts gunicorn |

## How `init.sh` decides to re-seed

Next to the database, `init.sh` keeps a stamp, `miiflask.db.pin`, which records what the database was built from:

```
measurand-taxonomy v0.3.0-beta <sha256 of MeasurandTaxonomyCatalog.xml>     (from resources.lock.json)
m-layer v2.0.0 <sha256 of source/json/manifest.json> <sha256 of m_layer.dmp> <sha256 of source/sqldump/manifest.json>
schema <sha256 of the ORM table DDL>
seeder <sha256 of dbinit.py and miiflask/mappers/ (except compare.py)>
kcdb <sha256 of the committed resources/kcdb/*.json files>
token <value of MIIFLASK_SEED_TOKEN, may be empty>
```

On every run, `init.sh` computes the stamp that the running release expects and compares it with the stored one:

- **They match.** It prints "Database is current, nothing to do" and returns at once.
- **The database or the stamp is missing, or the stamps differ.** It re-seeds and logs a diff of the stamp lines that changed.

A re-seed runs these steps:
1. It builds `miiflask.db.new.<pid>` next to the live database.
2. It checks that the key tables are not empty.
3. It swaps the new file in. The previous database and stamp are kept as `miiflask.db.prev` and `miiflask.db.pin.prev`.
4. It writes the new stamp last.

If seeding fails:
- When a database already exists, it is kept and served, and the stamp is left unchanged. The error goes to the log, and a stamp mismatch is retried on the next start.
- When no database exists yet, `init.sh` exits non-zero and the container does not start.

A seed loads M-Layer, the measurand taxonomy and the KCDB CMCs (`dbinit.py json --kcdb`); it takes under a minute locally (the KCDB step about 30 s) and longer on network storage.

In the container image, the pinned resources are fetched and verified at build time. A start, including a re-seed, therefore needs no network access, and an image tag always carries the same data.

## Deployment scenarios

| # | Scenario | What changes | Re-seed? | What to do |
|---|---|---|---|---|
| 1 | App update: routes, templates, config, dependencies | New image | No: the stamp still matches | Deploy the new tag |
| 2 | New data: a new taxonomy or m-layer tag | `resources.lock.json`, so a new image | **Yes, automatic** (data line changes) | Bump the pins (below), release, deploy |
| 3 | Data model change: tables or columns | `miiflask/flask/models/`, so a new image | **Yes, automatic** (`schema` line changes) | Deploy the new tag |
| 4 | Seeder or importer change that alters the data but not the tables | `dbinit.py`, `miiflask/mappers/` | **Yes, automatic** (`seeder` line changes) | Deploy the new tag |
| 4b | New KCDB data: a changed file in `resources/kcdb` (committed, not in the lock file) | New image | **Yes, automatic** (`kcdb` line changes) | Commit the file, release, deploy |
| 5 | Roll back to an earlier image | Older pins, schema and seeder | **Yes, automatic** if they differ | Redeploy the earlier tag |
| 6 | Re-seed with nothing changed (suspected corruption, or a test environment edited through `/admin`) | Nothing | Only on request | Change `MIIFLASK_SEED_TOKEN`, or delete the database (see Azure below) |
| 7 | First deploy, a new environment, or an empty volume | No database | Yes | Deploy; the first start seeds |
| 8 | App settings change only, other than the token | Settings | No | Azure restarts the app; `init.sh` finds the stamp current |

Scenario 2 counts as an app release because the lock file ships inside the image. As a result, every image tag identifies exactly one dataset, and a rollback (scenario 5) restores the matching data automatically. A data-only release is a version bump plus a changed `resources.lock.json`; it needs no code changes, and its PR diff shows only the data versions.

A change to any seeding code (scenario 4), even a comment-only change in `miiflask/mappers/`, causes one re-seed. A re-seed is cheap (about 10–30 s), so this errs on the side of rebuilding.

### Releasing new data (scenario 2)

1. Re-pin the resource to its new tag:
   ```bash
   python scripts/fetch_resources.py update m-layer v1.2.0
   python scripts/fetch_resources.py update measurand-taxonomy v0.4.0-beta
   ```
   `update` does the following:
   - downloads the tag;
   - checks that every pinned file and named path still exists;
   - recomputes the checksums and verifies every collection listed in m-layer's `manifest.json`;
   - installs the result into `resources/repo/`;
   - rewrites only that entry in `resources.lock.json`: tag, URL and checksums.

   It prints which checksums changed. If anything fails, the lock file is left untouched.
2. Run the test suite against the new data: `uv run python -m unittest discover`. To try a full seed, run `PYTHON="uv run python" sh init.sh ./instance-data`.
3. Commit `resources.lock.json`, bump `VERSION`, then open a PR, merge it and tag. Deploying the new image re-seeds automatically.

## Azure App Service (container)

The app runs the GHCR image. `APP_DATA_DIR` is set as an app setting.

### Required settings

| App setting | Value | Why |
|---|---|---|
| `APP_DATA_DIR` | A path on **persistent** storage, e.g. `/home/data/mii` (the image default) | The database and its stamp must survive restarts and redeploys |
| `WEBSITES_ENABLE_APP_SERVICE_STORAGE` | `true` (if `APP_DATA_DIR` is under `/home`) | Makes `/home` persistent storage; otherwise use an Azure Files path mapping |
| `WEBSITES_PORT` | `8000` | gunicorn listens on 8000 |
| `WEBSITES_CONTAINER_START_TIME_LIMIT` | e.g. `600` | Seeding runs before gunicorn starts listening; the default limit (230 s) may be too short for a seed on network storage |
| `MIIFLASK_SEED_TOKEN` | optional, any string | Change its value to force a single re-seed (scenario 6) |
| `SECRET_KEY` | optional, a long random string | Signs session cookies (flash messages, form CSRF tokens). Without it a random key is generated per start, so sessions reset on restart |

Azure App Service ignores the image's Docker `HEALTHCHECK`. Its own warm-up check waits for port 8000, which opens only after `init.sh` finishes.

### Forcing a re-seed without a shell: `MIIFLASK_SEED_TOKEN`

`init.sh --force` needs a shell, but on App Service the entrypoint runs it for you. Use the token instead:

1. In **Configuration → Application settings** (or with `az webapp config appsettings set`), set `MIIFLASK_SEED_TOKEN` to a new value. A date works well, e.g. `2026-12-07`.
2. Saving the setting restarts the app. `init.sh` sees the `token` line change, re-seeds, and records the new value.
3. Later restarts with the same value do nothing.

Any change to the value triggers exactly one re-seed. That includes clearing it or deleting the setting.

This replaces deleting the database by hand. The token is visible and auditable in the app settings, needs no SSH access, and keeps `miiflask.db.prev` for rollback.

Deleting `$APP_DATA_DIR/miiflask.db` (through SSH or the Kudu console, then restarting) still works as a fallback.

For scenarios 2–5, neither step is needed: deploying the new image tag is enough.

### Checking what happened

**Log stream** (or `az webapp log tail`) shows the `init.sh` output on each start:
- "Database is current, nothing to do";
- or "Database stamp differs from this release, re-seeding:" followed by the changed stamp lines;
- or an `ERROR:` line if seeding failed.

Through SSH, `cat $APP_DATA_DIR/miiflask.db.pin` shows the data versions currently being served.

### Restoring the previous database by hand

Normally you would redeploy the earlier image instead (scenario 5). To restore the previous database directly, use SSH:

```bash
cd "$APP_DATA_DIR"
mv miiflask.db.prev miiflask.db && mv miiflask.db.pin.prev miiflask.db.pin
```

Then restart the app. If the restored stamp doesn't match the running image, `init.sh` re-seeds again. So this only sticks when the running image matches the restored database.

### Cautions

- **Run one instance.** This is SQLite on file storage. With more than one instance, a re-seed runs in each one; the temp files are unique, but the last swap wins. Keep the plan at a single instance.
- **Deployment slots.** Before relying on slot swaps, confirm whether each slot's `APP_DATA_DIR` points to separate storage. A swap moves the image and settings, not the files in `APP_DATA_DIR`. After a swap, `init.sh` compares the stamp and re-seeds if needed.

## Service deployment (no container)

Run this on each deploy, before (re)starting gunicorn:

```bash
export APP_DATA_DIR=/var/lib/miiflask      # wherever the service keeps its data
sh init.sh "$APP_DATA_DIR"                  # add --force to re-seed regardless
```

- With no baked image, `init.sh` downloads the pinned resources into `resources/repo/` on first use. That needs network access; later runs reuse the verified copy.
- If `init.sh` re-seeds while gunicorn is still running, restart gunicorn afterwards. Open connections keep reading the old file until then.
- `MIIFLASK_SEED_TOKEN` works here too, if the service manager sets environment variables.

## Local / compose

```bash
sh init.sh /tmp/miiflask                      # or ./instance-data; relative paths are fine
APP_DATA_DIR=/tmp/miiflask gunicorn -w 1 wsgi:application

docker compose up --build                     # volume persists at /home/data/mii
MIIFLASK_SEED_TOKEN=$(date +%s) docker compose up -d   # force one re-seed
```
