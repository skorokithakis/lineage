# Lineage

A private family tree, in English and Greek, built on Django.

## Using Lineage

Anonymous visitors see the sign-in form at `/`; all family views require an authenticated account. Names and descriptions are shown as entered.

The app bar holds the global person search, the main navigation and the account menu. Search suggests people with their life spans; choosing one moves the tree to that person or opens their profile on other pages, and “Show all matches” opens the People list filtered by the query. The account menu switches language, offers Import GEDCOM and Administration to administrators, and signs out; signed-out pages show the language choices directly.

A person's header appears on their profile, in the tree panel and on their ancestry page. It shows their name and life span, tabs for Profile, Tree, Ancestry, Timeline and Relationships, and an editor toolbar with Edit, Add relative (Parent, Sibling, Partner, Child) and Add event. Editing forms open in dialogs; removals inside them can be undone from History.

- **Tree**: interactive canvas for the selected person, with pan, zoom, branch expansion and refocus. Selecting a person opens the docked editable profile.
- **People**: searchable list with life spans, an Add person dialog, and links to full profiles.
- **Ancestry**: reachable from a person's header. Shows a radial ancestor fan covering up to four generations (teal first parent line, blue second parent line) and a descendant chart covering up to five generations. The view flags when further ancestors or descendants exist beyond those caps. The fan has two parent slots per person and prefers biological parents; any additional parents omitted from it are flagged by name.
- **Relationships**: finds the shortest relationship between two people, describes it with sex-aware kinship terms (neutral terms when sex is unknown or other), and highlights the path. Unusual paths fall back to a related-to description while still showing the highlighted path.
- **Timeline**: life events grouped by year, with person and branch filters. The branch filter covers the selected person, their descendants and their partners. Undated events, including qualified Gramps dates stored as description text, appear in a separate group with their descriptions.
- **History**: attributed editing history with undo; an undo is refused when it would overwrite later edits.
- **Profiles**: edit a person, life events and relationships, and add parents, siblings, partners and children.

No photos or avatars are stored or displayed.

## Accounts and permissions

There is no sign-up. An administrator creates every account in the Django admin at `/admin/`, and each account has one role for the whole tree:

- Viewer: read the tree.
- Editor: read and change the tree.
- Administrator: everything, including accounts, the admin and undo.

Create the first administrator with `uv run ./manage.py createsuperuser` (on Dokku, `dokku run <app> ./manage.py createsuperuser`). Deactivate accounts instead of deleting them, so that the editing history keeps its authors.

All writes to the tree go through `main.editing`, which records who changed what and lets changes be undone. An undo is refused when it would overwrite later edits. To undo in the admin, select entries under "Editing history".

## Gramps import and export

Family data moves in GEDCOM 5.5.1, which Gramps reads and writes. Both commands run as an administrator account, which the import is attributed to. Keep family files out of the repository.

In Gramps, export the whole family tree as GEDCOM. Then check the file, and import it:

```bash
uv run ./manage.py import_gedcom family.ged --user <administrator> --dry-run
uv run ./manage.py import_gedcom family.ged --user <administrator>
uv run ./manage.py export_gedcom export.ged --user <administrator>
```

Write every export and backup to a new file, outside the repository. `export_gedcom` with a file name refuses to overwrite one, and lets only your account read it. Shell redirection does neither by itself, so the commands below that create files are for [fish](https://fishshell.com/): `>?` fails if the file exists, `umask 077` keeps the file private, and the time in the name keeps names fresh.

`-` reads standard input or writes standard output, for running in a container:

```fish
set administrator admin
set app lineage
docker compose exec -T web ./manage.py import_gedcom - --user $administrator < family.ged
dokku run --no-tty $app ./manage.py import_gedcom - --user $administrator < family.ged

umask 077
# With Docker Compose.
docker compose exec -T web ./manage.py export_gedcom - --user $administrator >? ../export-(date +%F-%H%M%S).ged
# With Dokku.
dokku run --no-tty $app ./manage.py export_gedcom - --user $administrator >? ../export-(date +%F-%H%M%S).ged
```

The import:

- needs a tree without people, and does not merge;
- imports everything or nothing, as one change that can be undone in the admin;
- refuses inconsistent input, such as missing references, impossible dates or ancestry cycles;
- lists data it would drop (notes, sources, media, alternative names, step and foster links and so on) and then imports only with `--accept-losses`.

Things to check after an import:

- Lineage uses marriage, divorce, `Partnership` and `Separation` events to identify relationships. Gramps omits the family relationship type from GEDCOM. For Gramps exports (`SOUR Gramps` in the header) only, Lineage assumes an undated marriage for each couple without one of these events, even if they have no children. The preview gives the total. Check for unmarried couples after import. For other exports, Lineage lists each such family without recording a partnership. If the family has no children, the import needs `--accept-losses`.
- Qualified dates (about, estimated, calculated, before, after, ranges, other calendars) are kept in the event's "date as written" field, such as `ABT 1900`, with the date fields left empty. The export writes the text back as the date. An event has either date fields or a written date, so clear the text when you enter an exact date. Descriptions are never read as dates.
- An adoption naming a parent that the family does not have stops the import. This includes `BOTH` in a family with one parent, which Gramps may write: fix the relationship in Gramps first.
- Union dates have no description to keep such text in. They are dropped, and the import needs `--accept-losses`.

An export holds people, sex, events, partnerships and parent links. It holds no accounts or editing history, so it is not a backup.

## Private data

Do not commit family data. Git and Docker builds ignore GEDCOM and Gramps files in any letter case, SQLite databases with their journal files, database dumps (also compressed), `imports/` and `backups/`. Git also ignores `.tickets/` and `.gnosis/`. Other names, such as a plain `.zip` archive, are not caught. Keep backups encrypted and outside the repository.

GEDCOM upload previews include the uploaded file and stay in the cache until confirmed or deleted, and after 15 minutes a preview is no longer accessible. Expired files are removed on the next access or cull, or whenever the cache is cleared. In production the cache is `/tmp/lineage-cache`: Harbormaster mounts `/tmp` as a temporary filesystem, so every restart clears previews; on Dokku, container recreation on deploy or restart clears them. The cache is never on a volume or in backups. Development uses an in-process cache.

## Backup and restore

SQLite is the normal database. A database file holds everything: the family, accounts, password hashes and history. Store it encrypted and outside the repository. Restore into the same or a newer version of the application, and try a restore before you need one.

The commands are for fish. Each backup goes to a new file that only your account can read: `>?` refuses to overwrite, and `umask 077` applies until you close that shell. A failed command can leave an empty or partial file, so check that it succeeded before you rely on the file. To restore, set `backup` to the file you want.

Backups use SQLite's online backup API, so the application can stay running. Stop the application before restoring.

With Docker Compose, `docker-compose.yml` keeps SQLite in the named `data` volume at `/data/db.sqlite3`:

```fish
# Back up. The app can stay running.
umask 077
set stamp (date +%F-%H%M%S)
set backup ../lineage-$stamp.sqlite3
set container_backup /tmp/backup-$stamp.sqlite3
docker compose exec -T web python -c 'import sqlite3, sys; source = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True); destination = sqlite3.connect(sys.argv[2]); source.backup(destination); destination.close(); source.close()' /data/db.sqlite3 $container_backup
and docker compose exec -T web cat $container_backup >? $backup
and docker compose exec -T web rm $container_backup

# Restore. This replaces the database, so stop the app first.
umask 077
set backup ../lineage-2026-01-01-120000.sqlite3
set stamp (date +%F-%H%M%S)
docker compose stop web
and docker compose run --rm --no-deps -T web python -c 'import sqlite3, sys; source = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True); destination = sqlite3.connect(sys.argv[2]); source.backup(destination); destination.close(); source.close()' /data/db.sqlite3 /data/db.sqlite3.rollback-$stamp
and docker compose cp $backup web:/data/restore.sqlite3
and docker compose run --rm --no-deps -T web python -c 'import os, sqlite3, sys; path = sys.argv[1]; size = os.path.getsize(path); conn = sqlite3.connect(path); ok = size > 0 and conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok" and conn.execute("SELECT count(*) FROM sqlite_master WHERE type = ? AND name = ?", ("table", "django_migrations")).fetchone()[0] > 0; sys.exit(0 if ok else 1)' /data/restore.sqlite3
and docker compose run --rm --no-deps -T web sh -c 'rm -f /data/db.sqlite3-wal /data/db.sqlite3-shm && mv /data/restore.sqlite3 /data/db.sqlite3'
and docker compose start web
```

For local development, the database is `db.sqlite3` in the repository. Do not use `cp` to replace the live database, which overwrites an existing file without validation.

```fish
# Back up. The app can stay running.
umask 077
set stamp (date +%F-%H%M%S)
set backup ../lineage-$stamp.sqlite3
set temporary (mktemp ./backup.sqlite3.XXXXXX)
and uv run python -c 'import sqlite3, sys; source = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True); destination = sqlite3.connect(sys.argv[2]); source.backup(destination); destination.close(); source.close()' db.sqlite3 $temporary
and cat $temporary >? $backup
and rm $temporary

# Restore. This replaces the database, so stop the app first.
umask 077
set backup ../lineage-2026-01-01-120000.sqlite3
set stamp (date +%F-%H%M%S)
set live db.sqlite3
set rollback ../lineage-rollback-$stamp.sqlite3
set staging (mktemp ./restore.sqlite3.XXXXXX)
and uv run python -c 'import sqlite3, sys; source = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True); destination = sqlite3.connect(sys.argv[2]); source.backup(destination); destination.close(); source.close()' $live $rollback
and cat $backup >$staging
and uv run python -c 'import os, sqlite3, sys; path = sys.argv[1]; size = os.path.getsize(path); conn = sqlite3.connect(path); ok = size > 0 and conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok" and conn.execute("SELECT count(*) FROM sqlite_master WHERE type = ? AND name = ?", ("table", "django_migrations")).fetchone()[0] > 0; sys.exit(0 if ok else 1)' $staging
and rm -f $live-wal $live-shm
and mv $staging $live
```

If the restore stops with an error before the final `mv`, the live database is unchanged; delete any `restore.sqlite3.*` file left locally or `/data/restore.sqlite3` in the container. A rollback snapshot of the previous database is kept as `../lineage-rollback-<time>.sqlite3` locally and `/data/db.sqlite3.rollback-<time>` in the Compose volume.

With the optional PostgreSQL path on Dokku, restore into a new database service, so that the old one stays until you have checked the result:

```fish
# Back up.
umask 077
set app lineage
set db lineage-db
set new_db lineage-db-restored
dokku postgres:export $db >? ../lineage-(date +%F-%H%M%S).dump

# Restore.
set backup ../lineage-2026-01-01-120000.dump
dokku ps:stop $app
dokku postgres:create $new_db
dokku postgres:import $new_db < $backup
dokku postgres:unlink $db $app
dokku postgres:link $new_db $app
dokku ps:start $app
```

## Translations

Greek strings are in `locale/el/LC_MESSAGES/django.po`. After editing them, run `uv run ./manage.py compilemessages -l el` (needs GNU gettext) and commit the `.mo` file.

## Running locally

Development uses uv. `docker-compose.yml` is for production only (see Harbormaster deployment).

```bash
uv sync
uv run ./manage.py migrate
uv run ./manage.py runserver
```

The app runs at [http://localhost:8000/](http://localhost:8000/). Create the first administrator with `uv run ./manage.py createsuperuser`, then create the other accounts in `/admin/`.

### QA with Symphony

Symphony runs `.symphony/setup` once after a fresh clone and `.symphony/serve` while a ticket is in QA:

```bash
.symphony/setup
.symphony/serve
```

`setup` installs dependencies, migrates the SQLite database, and creates the superuser `admin` with password `admin` and email `admin@example.com`. `serve` listens on `0.0.0.0:${PORT:-8000}`.

## Environment variables

Local development needs no configuration: SQLite uses `db.sqlite3` in the repository and the cache is in-process. Production mode is enabled by `PRODUCTION=1`, which the Dockerfile sets for every process in the image. In production, these are required at startup:

- `SECRET_KEY`
- `ALLOWED_HOSTS`: comma-separated host names. `localhost` is always added.
- `DATABASE_URL` or `SQLITE_PATH`:
  - `DATABASE_URL`: PostgreSQL URL in `postgres://user:password@host:port/name` format, supplied by the Dokku PostgreSQL link.
  - `SQLITE_PATH`: path to the SQLite database file, set by `docker-compose.yml`. Without either variable, production startup fails instead of writing the database into the image.

Error reporting to Sentry is switched off, because its events could carry family data.

## Dokku deployment

PostgreSQL is the optional non-SQLite path on Dokku. Create the app and its PostgreSQL service, then link the database:

```bash
dokku apps:create <app>
dokku postgres:create <db>
dokku postgres:link <db> <app>
```

Point Dokku at the configuration files in `misc/dokku`. Without these, Dokku silently skips the predeploy migrations and startup checks:

```bash
dokku app-json:set <app> appjson-path misc/dokku/app.json
dokku ps:set <app> procfile-path misc/dokku/Procfile
```

Use `--global` in place of `<app>` if you want the paths set for every app.

The template's `misc/dokku/app.json` defines two startup checks: `/` must respond (the sign-in page for anonymous visitors) and `/health/` must return `ok` after checking the database and cache. Both checks send `Host: localhost`, which the settings allow automatically in production. The predeploy script runs `manage.py migrate --noinput`.

Configure the required settings and point Dokku at your domain:

```bash
dokku config:set <app> SECRET_KEY=<secret> ALLOWED_HOSTS=<domain>,www.<domain>
dokku domains:set <app> <domain>
```

Nginx terminates TLS and forwards requests to the app; configure a certificate with your preferred Dokku certificate plugin.

## Harbormaster deployment

`docker-compose.yml` is the production deployment, used by Harbormaster. It runs the production image behind uwsgi on `127.0.0.1:55748`, with SQLite in a named volume at `/data/db.sqlite3`. The app requires these environment variables:

- `SECRET_KEY`
- `ALLOWED_HOSTS`: comma-separated host names. `localhost` is always added.

The compose file supplies `SQLITE_PATH` itself. The SQLite database is in a plain named volume, so `manage_volumes: true` in the Harbormaster app entry makes Harbormaster back it with a host directory. From `repos/lineage/`, create the first administrator with no exported variables:

```bash
docker compose exec web ./manage.py createsuperuser
```

## GitHub Actions deployment

The workflow in `.github/workflows/ci.yml` runs pre-commit in both the template repository and generated projects. Tests run only in generated projects, on pull requests and pushes to `master`. Deployment runs on pushes to `master` after pre-commit and tests pass, and only when `DOKKU_REMOTE` is configured.

Set these in the generated repository:

- Variable `DOKKU_REMOTE`: `ssh://dokku@<host>:<port>/<app>`.
- Variable `DOKKU_KNOWN_HOSTS`: the Dokku host key entry, for example the output of `ssh-keyscan -p <port> <host>`. `ssh-keyscan` does not authenticate the host, so compare its fingerprint (`ssh-keygen -lf`) with the one on the server (`ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub`) before you save it.
- Secret `DOKKU_SSH_KEY`: an SSH private key allowed to push to the app.

With the GitHub CLI, save the scanned host key to a file, verify its fingerprint against the server (for example with `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub` on the server), then upload that same file:

```bash
ssh-keyscan -p <port> <host> > known_hosts_file
ssh-keygen -lf known_hosts_file
gh variable set DOKKU_REMOTE --body 'ssh://dokku@<host>:<port>/<app>'
gh variable set DOKKU_KNOWN_HOSTS < known_hosts_file
gh secret set DOKKU_SSH_KEY < deploy_key
```

The deploy job verifies the host against `DOKKU_KNOWN_HOSTS` with strict host key checking.

## License

Copyright © Stavros Korokithakis. See the [LICENSE](LICENSE) file for the license terms.
