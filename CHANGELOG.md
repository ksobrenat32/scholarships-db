# Changelog

## Audit fixes (branch `fix/audit-fixes`)

### Before upgrading

Back up the database and the media volume before starting. The media folder is
not in the database backup.

```bash
# PostgreSQL example
pg_dump -U "$POSTGRES_USER" -h "$POSTGRES_HOST" "$POSTGRES_DB" > backup.sql
# Media example (adjust the mount path)
tar czf media-backup.tar.gz /path/to/your/media
```

#### 1. Find duplicate active applications

Migration `0003` keeps the oldest active application per becario and changes
the rest to `E` (error) with the note
`Solicitud duplicada: solo se permite una solicitud activa por becario.`

Run this first to see what will change:

```sql
SELECT becario_id, COUNT(*) AS activas
FROM becas_sntsa_solicitud
WHERE estado IN ('R', 'P')
GROUP BY becario_id
HAVING COUNT(*) > 1;
```

After the upgrade, review the deactivated rows:

```sql
SELECT id, becario_id, estado, notas
FROM becas_sntsa_solicitud
WHERE estado = 'E' AND notas LIKE 'Solicitud duplicada:%';
```

Reactivate the correct application from the Django admin if the oldest one is
not the right one.

#### 2. Resolve duplicate CURPs — required

Migration `0005` adds a unique index on `Becario.curp`. It aborts with a
`RuntimeError` listing the offending CURPs while duplicates exist, and the
container will not start. Find them:

```sql
-- PostgreSQL
SELECT curp, COUNT(*) AS total, array_agg(id ORDER BY id) AS ids
FROM becas_sntsa_becario
GROUP BY curp
HAVING COUNT(*) > 1;
```

```sql
-- SQLite
SELECT curp, COUNT(*) AS total, group_concat(id) AS ids
FROM becas_sntsa_becario
GROUP BY curp
HAVING COUNT(*) > 1;
```

For each duplicate:

1. Decide which profile to keep (normally the oldest one with the active
   application).
2. If an application must stay, move it to the surviving profile **before**
   deleting the duplicate:
   ```sql
   -- Only if this does not create two active (R/P) applications for the
   -- survivor. Otherwise mark the moved application as 'E' first.
   UPDATE becas_sntsa_solicitud SET becario_id = <keep_id>
   WHERE becario_id = <duplicate_id>;
   ```
3. Delete the duplicate `Becario` in the Django admin. Deleting it also
   deletes its applications and their uploaded files, so download anything
   that must be kept first.
4. Re-run the duplicate query until it returns no rows.

#### 3. Terminate TLS before upgrading

From this release, `DEBUG=False` enables `SECURE_SSL_REDIRECT` and Secure
session/CSRF cookies. A deployment that still publishes port 8000 over plain
HTTP will redirect every request to an HTTPS endpoint it cannot serve.

Before upgrading, put Caddy, nginx or a load balancer in front of the app,
publish the application port only on localhost, and set:

```bash
URL=https://becas.example.com
DEBUG=False
```

See the HTTPS section of `README.md`.

#### 4. Set the environment explicitly

- `DATABASE_TYPE` now defaults to `postgresql` in the entrypoint (matching
  Django's default). Set it explicitly to `postgresql` or `sqlite`.
- `DEMO=True` is only for disposable demo deployments.
- `SECRET_KEY` is required whenever `DEMO` is not true.
- Behind the documented reverse proxy, set `TRUST_X_FORWARDED_FOR=True` so
  sign-in throttling is keyed by the real client address. Leave it `False`
  when the app is reachable directly.

### Apply the release

```bash
# Container deployments: pull the new image and recreate the app container.
podman pull ghcr.io/ksobrenat32/scholarships-db:latest
podman rm -f scholarships-app
podman run -d --name scholarships-app --pod scholarships --env-file .env \
    -v /path/to/your/media:/code/media:z \
    ghcr.io/ksobrenat32/scholarships-db:latest
```

The entrypoint runs `python manage.py migrate --noinput` before starting
gunicorn. For native deployments run it yourself:

```bash
python manage.py migrate
```

Migration `0007_loginattempt` creates the table used by the sign-in rate
limiter. It has no data step.

### After upgrading

```bash
# Inside the app container or the active virtualenv
python manage.py showmigrations becas_sntsa   # every migration should be [X]
python manage.py check --deploy               # with production environment
```

- Sign in successfully, open a becario document, and submit one test
  application.
- If this release changed `becas_sntsa/fixtures/initial_data.json`, apply it
  manually in production. The entrypoint only seeds an empty database, so
  restarts do not overwrite lookup data edited in the admin:
  ```bash
  python manage.py loaddata initial_data.json
  ```
- Users whose stored phone number is not exactly 10 digits will be asked to
  correct it the next time they save their profile. Names with hyphens,
  apostrophes, periods or `ü` are now accepted.

### Other behavior changes in this release

- Sign-in failures are counted per username and client address in the database,
  so the limit is shared by all gunicorn workers, no longer locks out every
  user behind the reverse proxy, and failures from one address do not lock a
  user out everywhere. Counters expire after 15 minutes.
- Uploaded files are deleted after the database transaction commits, and
  replaced files are removed for admin edits as well.
- Demo mode runs gunicorn with `--preload`, so all workers share the generated
  `SECRET_KEY` and sessions/email links work.
