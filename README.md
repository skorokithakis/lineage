# Lineage

A private family tree, in English and Greek, built on Django.

## Using Lineage

Anonymous visitors see the sign-in form at `/`; all family views require an authenticated account. Use the language selector in the header to switch between English and Greek. Names and descriptions are shown as entered.

- **Tree**: interactive canvas for the selected person, with search, pan, zoom, branch expansion and refocus. Selecting a person opens the docked editable profile.
- **People**: searchable list, adding people, and links to full profiles.
- **Ancestry**: reachable from the header or a person profile. Shows a radial ancestor fan covering up to four generations (teal first parent line, blue second parent line) and a descendant chart covering up to five generations. The view flags when further ancestors or descendants exist beyond those caps. The fan has two parent slots per person and prefers biological parents; any additional parents omitted from it are flagged by name.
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
docker compose exec -T web ./manage.py import_gedcom - --user <administrator> < family.ged
dokku run --no-tty <app> ./manage.py import_gedcom - --user <administrator> < family.ged

umask 077
# With Docker Compose.
docker compose exec -T web ./manage.py export_gedcom - --user <administrator> >? ../export-(date +%F-%H%M%S).ged
# With Dokku.
dokku run --no-tty <app> ./manage.py export_gedcom - --user <administrator> >? ../export-(date +%F-%H%M%S).ged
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

GEDCOM upload previews include the uploaded file and stay in the Redis cache until confirmed, deleted, or expired after 15 minutes. Run Redis without persistence on every deployment: disable RDB snapshots and AOF, and keep Redis out of backups. `docker-compose.harbormaster.yml` already starts Redis with `--save "" --appendonly no`. For other deployments, including Dokku's linked Redis service, disable snapshots and AOF on that instance.

## Backup and restore

A database dump holds everything: the family, accounts, password hashes and history. Store it encrypted and outside the repository. Restore into the same or a newer version of the application, and try a restore before you need one.

The commands are for fish. Each backup goes to a new file that only your account can read: `>?` refuses to overwrite, and `umask 077` applies until you close that shell. A failed command can leave an empty or partial file, so check that it succeeded before you rely on the file. To restore, set `backup` to the file you want.

With Docker Compose:

```fish
# Back up.
umask 077
docker compose exec -T db pg_dump -U postgres -Fc postgres >? ../lineage-(date +%F-%H%M%S).dump

# Restore. This replaces the database.
set backup ../lineage-<time>.dump
docker compose stop web
docker compose up -d --wait db
docker compose exec -T db dropdb -U postgres --maintenance-db=template1 --force postgres
docker compose exec -T db createdb -U postgres --maintenance-db=template1 postgres
docker compose exec -T db pg_restore -U postgres -d postgres --exit-on-error < $backup
docker compose up web
```

With Dokku, restore into a new database service, so that the old one stays until you have checked the result:

```fish
# Back up.
umask 077
dokku postgres:export <db> >? ../lineage-(date +%F-%H%M%S).dump

# Restore.
set backup ../lineage-<time>.dump
dokku ps:stop <app>
dokku postgres:create <new-db>
dokku postgres:import <new-db> < $backup
dokku postgres:unlink <db> <app>
dokku postgres:link <new-db> <app>
dokku ps:start <app>
```

For local SQLite, stop the application first. Do not use `cp`, which overwrites an existing file.

```fish
# Back up.
umask 077
cat db.sqlite3 >? ../lineage-(date +%F-%H%M%S).sqlite3

# Restore. The live database is replaced only after every step before has succeeded.
umask 077
set backup ../lineage-<time>.sqlite3
set temporary (mktemp ./restore.sqlite3.XXXXXX)
and cat $backup >$temporary
and test -s $temporary
and uv run python -c 'import sqlite3, sys; sys.exit(sqlite3.connect(sys.argv[1]).execute("PRAGMA quick_check").fetchone() != ("ok",))' $temporary
and begin
    not test -e db.sqlite3
    or cat db.sqlite3 >? ../lineage-replaced-(date +%F-%H%M%S).sqlite3
end
and mv $temporary db.sqlite3
```

If the restore stops with an error, the live database is unchanged; delete the `restore.sqlite3.*` file it leaves. The previous database is kept as `../lineage-replaced-<time>.sqlite3`.

## Translations

Greek strings are in `locale/el/LC_MESSAGES/django.po`. After editing them, run `uv run ./manage.py compilemessages -l el` (needs GNU gettext) and commit the `.mo` file.

## Running locally

With Docker Compose (PostgreSQL and Redis):

```bash
docker compose up
```

The app runs at [http://localhost:8000/](http://localhost:8000/). Compose runs migrations before starting the development server. Rebuild with `docker compose build` after changing dependencies or the Dockerfile.

Without Compose (SQLite):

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

Local development needs no configuration. Production mode is enabled by `PRODUCTION=1`, which the Dockerfile sets for every process in the image (Compose turns it off). In production, these are required at startup:

- `SECRET_KEY`
- `ALLOWED_HOSTS`: comma-separated host names. `localhost` is always added.
- `REDIS_URL`: supplied by the Dokku Redis link, or set by `docker-compose.harbormaster.yml`. The Redis instance must disable RDB snapshots and AOF so that uploaded GEDCOM previews are not persisted.
- `DATABASE_URL`: supplied by the Dokku PostgreSQL link. When it is unset, as under Harbormaster, the app instead connects to the `db` service with `POSTGRES_PASSWORD`, which must then be set.

Error reporting to Sentry is switched off, because its events could carry family data.

## Dokku deployment

Create the app and its backing services, then link the database and Redis:

```bash
dokku apps:create <app>
dokku postgres:create <db>
dokku postgres:link <db> <app>
dokku redis:create <redis>
dokku redis:link <redis> <app>
```

Point Dokku at the configuration files in `misc/dokku`. Without these, Dokku silently skips the predeploy migrations and startup checks:

```bash
dokku app-json:set <app> appjson-path misc/dokku/app.json
dokku ps:set <app> procfile-path misc/dokku/Procfile
```

Use `--global` in place of `<app>` if you want the paths set for every app.

The template's `misc/dokku/app.json` defines two startup checks: `/` must respond (the sign-in page for anonymous visitors) and `/health/` must return `ok` after checking PostgreSQL and Redis. Both checks send `Host: localhost`, which the settings allow automatically in production. The predeploy script runs `manage.py migrate --noinput`.

Configure the required settings and point Dokku at your domain:

```bash
dokku config:set <app> SECRET_KEY=<secret> ALLOWED_HOSTS=<domain>,www.<domain>
dokku domains:set <app> <domain>
```

Nginx terminates TLS and forwards requests to the app; configure a certificate with your preferred Dokku certificate plugin.

## Harbormaster deployment

Harbormaster uses `docker-compose.harbormaster.yml`, which runs the production image behind uwsgi on `127.0.0.1:55748`, with PostgreSQL and Redis as services. The app requires these environment variables:

- `SECRET_KEY`
- `ALLOWED_HOSTS`: comma-separated host names. `localhost` is always added.
- `POSTGRES_PASSWORD`: passed to both the `main` and `db` services and used directly as the database password, so it can contain any characters, including `@`.

Upgrading an existing deployment: `POSTGRES_PASSWORD` must match the current `postgres` role password on existing volumes. If the volume was initialized with the previous fixed password, rotate the role password in place to match the secret before deploying. Never recreate the volume.

The compose file supplies `REDIS_URL` itself. The PostgreSQL data is in a plain named volume, so `manage_volumes: true` in the Harbormaster app entry makes Harbormaster back it with a host directory. From `repos/lineage/`, create the first administrator with no exported variables:

```bash
docker compose -f docker-compose.harbormaster.yml exec main ./manage.py createsuperuser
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
