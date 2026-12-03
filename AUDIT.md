# Audit TODO

Work queue for the repository audit run on 2026-12-03 against commit `360f6cd`.
The detailed explanations live in the audit report; this file tracks what to do and when it is done.

- **Scope:** whole repo (`becas/`, `becas_sntsa/`, templates, deploy files, CI).
- **Baseline:** 118 tests pass; `makemigrations --check` reports no drift.
- **Order:** fix top to bottom. Items 3, 6, and 12 interact; read their notes.
- **Legend:** `[ ]` open, `[x]` done.

Useful commands:

```bash
DEMO=True python manage.py test
DEMO=True python manage.py makemigrations --check --dry-run
DEMO=True python manage.py check
```

## Must fix

- [x] **1. Stop uploaded files from running in the browser** — [views.py:538-539](becas_sntsa/views.py#L538-L539)
  - **Issue:** `download_file` returns uploads inline with a guessed content type. A worker can upload `evil.html`; an admin who opens it runs the script with the admin session.
  - **Fix:** `return FileResponse(open(real_path, 'rb'), as_attachment=True)`.
  - **Done when:** a downloaded `.html` upload arrives with `Content-Disposition: attachment` and does not render.
  - **Test:** upload an `.html` file, request its URL, assert the attachment header.

- [x] **2. Use the Django auth forms in signup and signin** — [views.py:112-145](becas_sntsa/views.py#L112-L145), [views.py:175-187](becas_sntsa/views.py#L175-L187)
  - **Issue:** views read raw POST keys. Password validators never run (password `1` is accepted), and a post missing `password1` or `password` returns HTTP 500.
  - **Fix:** signup with `UserCreationForm(request.POST)` and `form.save()`; signin with `AuthenticationForm(request, data=request.POST)` and `form.get_user()`. Keep the username check through `validar_curp`.
  - **Done when:** weak passwords are rejected, missing fields return a form page, and both cases have tests.
  - **Note:** existing tests use `newpassword`; check whether the common-password validator rejects it and update the test data.

- [x] **3. Make demo mode opt-in and fail closed** — [settings.py:35-38](becas/settings.py#L35-L38), [settings.py:58-62](becas/settings.py#L58-L62), [entrypoint.sh:8](entrypoint.sh#L8)
  - **Issue:** `DEBUG` and `DEMO` default to true, `SECRET_KEY` falls back to a random value, and demo mode creates `admin/admin`. A deploy that misses env vars exposes a known admin login. Multiple gunicorn workers with a random secret also break sessions and tokens at random.
  - **Fix:** default `DEMO=False` and `DEBUG=False`; require `DEMO=True` explicitly; stop startup in production when `SECRET_KEY` is empty.
  - **Done when:** a container started without env does not create `admin/admin`, and production refuses to start without a secret.
  - **Note:** prerequisite for item 12 (multiple workers).

## Should fix

- [x] **4. Give users a way out of the verification dead end, and time out email** — [views.py:231-266](becas_sntsa/views.py#L231-L266), [settings.py:179-191](becas/settings.py#L179-L191)
  - **Issue:** one activation email is sent (token valid three days) and there is no resend. A typo, spam filter, or expired link leaves the account inactive with the CURP taken. Email sends run inside the request without `EMAIL_TIMEOUT`; a stalled SMTP server blocks the only worker.
  - **Fix:** set `EMAIL_TIMEOUT = 10`; let an inactive account with a correct password request a fresh activation email (or add an admin action).
  - **Done when:** a mocked SMTP hang cannot block the request beyond the timeout, and an inactive user can receive a new link.

- [x] **5. Serve the site over HTTPS and mark cookies secure** — [README.md:89](README.md#L89), [settings.py:102-111](becas/settings.py#L102-L111)
  - **Issue:** the documented deployment publishes port 8000 over plain HTTP; there are no secure-cookie or proxy-header settings. Passwords, sessions, and documents travel in clear text.
  - **Fix:** terminate TLS in front; set `SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')`, `SECURE_SSL_REDIRECT = True`, `SESSION_COOKIE_SECURE = True`, `CSRF_COOKIE_SECURE = True`.
  - **Done when:** plain HTTP redirects to HTTPS and both cookies carry `Secure`.
  - **Note:** deployment change, not just code.

- [x] **6. Make duplicate applications impossible in the database** — [views.py:363-370](becas_sntsa/views.py#L363-L370), [models.py:340-346](becas_sntsa/models.py#L340-L346)
  - **Issue:** the views check-then-insert; the database rule blocks only status `P`, while new rows are `R`. Two simultaneous posts with more than one worker both pass. The test at [tests.py:914](becas_sntsa/tests.py#L914) asserts duplicate `R` rows are allowed.
  - **Fix:** change the unique rule to `Q(estado__in=['R', 'P'])`, add the migration, and handle `IntegrityError` in the three create views.
  - **Done when:** a second `R` application for the same child is rejected, and the existing test is updated.

- [x] **7. Cap upload size and stop files being written on failed saves** — [views.py:219-234](becas_sntsa/views.py#L219-L234)
  - **Issue:** no size or type validators exist; `create_trabajador` does not stop a user who already has a profile. I verified a second post leaves a file in `media/talon_pago/` even though the insert fails. Any logged-in user can fill the disk.
  - **Fix:** redirect to `becas` when `request.user.trabajador` exists; add a max-size validator (for example 10 MB) to the file fields.
  - **Done when:** a duplicate create writes no file and an oversized upload is rejected.

- [x] **8. Stop production startup from rewriting lookup data and generating migrations** — [entrypoint.sh:15-19](entrypoint.sh#L15-L19), [entrypoint.sh:65-70](entrypoint.sh#L65-L70)
  - **Issue:** every start runs `makemigrations` and `loaddata initial_data.json`. `loaddata` updates rows by primary key, so admin edits to `Grado`, `Puesto`, or `LugarAdscripcion` are reset on restart. The image copies code as root, so the app user cannot write a migration anyway.
  - **Fix:** remove `makemigrations`; load the fixture only when the lookup tables are empty, or move that data into a migration.
  - **Done when:** restarting the container preserves an admin-edited lookup row and writes no migration files.

- [x] **9. Fix or delete the Makefile reset** — [Makefile:4-5](Makefile#L4-L5)
  - **Issue:** `clear` removes `db/db.sqlite3` (the real file is `db.sqlite3`) and deletes all migration files. After a model change, `make` regenerates `0001_initial` while the old database still marks it applied, so `migrate` skips it.
  - **Fix:** remove the Makefile and point to `dev.sh`, or fix the path and stop deleting migrations.
  - **Done when:** a reset removes the real SQLite file and leaves migrations alone.

- [x] **10. Show form errors to users** — [create_trabajador.html:11-15](becas_sntsa/templates/create_trabajador.html#L11-L15), [create_solicitud_aprovechamiento.html:11-15](becas_sntsa/templates/create_solicitud_aprovechamiento.html#L11-L15)
  - **Issue:** the create templates render only a generic message; Django field errors are never printed. Submitting `promedio=11` or omitting `boleta` shows only "Error en la solicitud".
  - **Fix:** render `{{ form.non_field_errors }}` and each field's `{{ field.errors }}` (or use `{{ form.as_p }}`). Apply to the three solicitud forms, create_becario, and create_trabajador.
  - **Done when:** an invalid submission shows the specific reason.

- [x] **11. Export `DATABASE_TYPE` in the entrypoint** — [entrypoint.sh:34](entrypoint.sh#L34), [settings.py:42](becas/settings.py#L42)
  - **Issue:** `DATABASE_TYPE=${DATABASE_TYPE:-sqlite}` sets a shell variable but does not export it. Without the env var, the script takes the SQLite branch while Django defaults to PostgreSQL.
  - **Fix:** `export DATABASE_TYPE="${DATABASE_TYPE:-sqlite}"`.
  - **Done when:** a container with no `DATABASE_TYPE` uses SQLite in both the script and Django.

- [ ] **12. Run more than one gunicorn worker** — [entrypoint.sh:81](entrypoint.sh#L81)
  - **Issue:** the default is one synchronous worker, so one request at a time. A slow document upload blocks every other user, and synchronous email makes it worse.
  - **Fix:** start with `--workers 3 --threads 2`.
  - **Depends on:** items 3 (fixed `SECRET_KEY`) and 6 (database rule against duplicate applications).
  - **Done when:** a slow upload does not block a second request.

- [ ] **13. Pin the CI Python version** — [test.yml:21](.github/workflows/test.yml#L21), [requirements.txt:6](requirements.txt#L6), [Dockerfile:2](Dockerfile#L2)
  - **Issue:** the workflow asks for `'3.x'` (today 3.15), but `psycopg2-binary==2.9.11` has no 3.15 wheel. pip falls back to a source build, which fails without `pg_config` (verified locally). The Docker image pins 3.13.
  - **Fix:** pin `python-version: '3.13'` in the test workflow.
  - **Done when:** CI installs the requirements without compiling psycopg2.

- [ ] **14. Use one CURP rule** — [views.py:116](becas_sntsa/views.py#L116), [forms.py:16-22](becas_sntsa/forms.py#L16-L22)
  - **Issue:** the signup regex is looser than `validar_curp`. `ABCD000000HABCDE00` registers but fails the app's own validation.
  - **Fix:** call `validar_curp` in `signup` and delete the view's regex.
  - **Done when:** signup rejects a CURP that `validar_curp` rejects.

- [ ] **15. Rate-limit sign-in** — [views.py:162-187](becas_sntsa/views.py#L162-L187)
  - **Issue:** unlimited password guesses on a public form. Usernames are CURPs derived from name, birth date, and state, so they are guessable or discoverable.
  - **Fix:** a small cache counter that blocks a username or IP for 15 minutes after five failures.
  - **Done when:** the sixth failed attempt is blocked and the block expires.
  - **Note:** more important after item 2 is fixed, but still needed.

- [ ] **16. Decide and enforce one profile per child** — [forms.py:67-72](becas_sntsa/forms.py#L67-L72), [models.py:224](becas_sntsa/models.py#L224)
  - **Issue:** `Becario.curp` is not unique. A worker can register the same child twice and submit two applications. Two working parents may also both register the child.
  - **Fix:** reject a duplicate CURP in `BecarioCreateForm.clean_curp` at minimum; add a database unique rule if one profile per child is the rule.
  - **Done when:** the same child cannot end up with two active applications.

- [ ] **17. Keep test uploads out of the real media folder** — [tests.py:456](becas_sntsa/tests.py#L456)
  - **Issue:** no test overrides `MEDIA_ROOT`; a local run left more than 2,300 files in `media/`, and every run adds more.
  - **Fix:** point `MEDIA_ROOT` at a `tempfile.mkdtemp()` directory for the tests and remove it afterwards.
  - **Done when:** `media/` gains no files after a test run.

- [ ] **18. Delete documents when their records are deleted or replaced** — [models.py:145](becas_sntsa/models.py#L145), [views.py:258-259](becas_sntsa/views.py#L258-L259)
  - **Issue:** Django does not delete files on row deletion, and the views do not delete old files on replace. The email-failure rollback deletes the `Trabajador` but leaves the payroll stub; old INE, CURP, and medical certificates stay on disk.
  - **Fix:** a `post_delete` hook for the file models, and delete the old file when an edit view replaces it.
  - **Done when:** deleting a row removes its files and replacing a file removes the previous one.

## Nice to have

- [ ] **19. Remove the unused, wrong CURP date helper** — [models.py:238-264](becas_sntsa/models.py#L238-L264)
  - **Issue:** `get_fecha_nacimiento` treats years above 23 as 1900s; a 2024 birth returns 1924. Only tests call it (and `get_sexo`).
  - **Fix:** delete both helpers and their tests, or compute the century from today's date if they will be displayed.
  - **Done when:** no references remain.

- [ ] **20. Remove dead configuration and artifacts** — [settings.py:99](becas/settings.py#L99), [settings.py:169](becas/settings.py#L169), [Dockerfile:12](Dockerfile#L12), [requirements.txt:7](requirements.txt#L7)
  - **Issue:** `STATICFILES_STORAGE` is ignored by Django 5.2 (use `STORAGES`); `becas_sntsa.templatetags` is registered as an app; the Docker volume references an unused `config.yaml`; `.coverage` is committed; `PyYAML` is installed but never imported.
  - **Fix:** move the storage setting to `STORAGES`, drop the app entry and the volume, remove `.coverage`, and remove `PyYAML` from requirements.
  - **Done when:** `manage.py check` is clean and the dependency is gone.

## Smaller items not in the numbered findings

- [ ] Validate `telefono` and `nombre` on the server: a POST with `telefono=abcdefghij` is saved today; only client-side JavaScript checks it. Add a form or model validator.
- [ ] Simplify the `download_file` permission check: it runs one query per child and one per application, plus subclass lookups. Replace it with database filters if downloads get slow.
- [ ] Add `select_related('becario')` to the `ver_solicitudes` querysets; the template queries the child for every row.
- [ ] Make sign-out a POST with CSRF instead of a GET link, if logout-CSRF matters.

## What was not checked

- No browser run, no concurrent-request test, no PostgreSQL run, no real SMTP send, no Docker image build.
- The repo's `venv/` is broken after a system Python upgrade; the suite was run in a temporary environment.
- The local checkout is behind `origin/main` (#31); later dependency bumps were not audited.
- The line links point at commit `360f6cd`; they can drift after edits.
