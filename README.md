# Institution Test Generator

Examination-paper generation platform for schools and academies (V1: **English** only). Django + PostgreSQL + HTMX, Chromium for PDFs.
See `ARCHITECTURE.md` (structure, decisions, deviations) and `PROJECT_REQUIREMENTS.md` (scope and status).

## 1. Install
```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements/dev.txt          # production: requirements/prod.txt
playwright install chromium                  # PDF rendering (or set CHROMIUM_PATH to a Chromium / chrome-headless-shell binary)
```
Optional libraries (`ortools`, `openpyxl`, `PyMuPDF`, `python-docx`, `playwright`) are in `requirements/base.txt`; the app has fallbacks
for most of them (see ARCHITECTURE.md).

## 2. PostgreSQL
```bash
sudo -u postgres psql -c "CREATE USER itg WITH PASSWORD 'itg';" -c "CREATE DATABASE itg OWNER itg;"
```

## 3. Environment
```bash
cp .env.example .env        # edit, then export the variables (e.g. `set -a; source .env; set +a`)
```
Key variables: `DJANGO_SECRET_KEY`, `DATABASE_URL=postgres://user:pass@host:5432/itg`, `DJANGO_ALLOWED_HOSTS`, `MEDIA_ROOT`,
`CHROMIUM_PATH`, `GENERATOR_SOLVER` (`auto|cpsat|local`), optional `AI_PROVIDER/AI_API_KEY/AI_MODEL/AI_BASE_URL`.
No key is required for the application to work.

## 4. Database, reference data, admin user
```bash
python manage.py migrate
python manage.py seed_reference_data          # question types + subjects (English enabled). Run once on every install.
python manage.py createsuperuser              # then tick "is platform admin" in /admin/ if you want shared-bank rights
```
Academic data (boards, curricula, classes, chapters, topics) is entered in **/admin/** (`Academics`). Nothing is hard-coded.

## 5. Demo data (development only)
```bash
python manage.py seed_demo
```
Creates a fake **DEMO** board, Class 9 English with 3 chapters, ~53 clearly labelled DEMO questions (data in
`apps/question_bank/fixtures/demo_english.json`), the "Demo Academy" institution and users
`owner@ / teacher@ / reviewer@ / platform@demo.test` (password `demo-pass-12345`). It is not an official question bank.

## 6. Run
```bash
python manage.py runserver
```
Open http://localhost:8000 and sign in, or register your institution at `/accounts/register/`.

Typical flow: Institution Settings (name, logo) → User Management → Question Bank / Bulk Import → reviewer approves & publishes →
Paper Generator (7 steps) → Paper Editor → Paper Design Studio → Finalize → Documents (4 PDFs).

## 7. Tests
```bash
python manage.py test tests            # or: pytest
```
PDF tests need Chromium (`CHROMIUM_PATH`) and `pypdf`; they are skipped otherwise.

## 8. Production deployment
```bash
export DJANGO_SETTINGS_MODULE=config.settings.production
python manage.py collectstatic --noinput && python manage.py migrate
gunicorn config.wsgi:application --bind 127.0.0.1:8000 --workers 3 --timeout 120
```
* Put nginx (TLS) in front; set `DJANGO_ALLOWED_HOSTS`, `DJANGO_CSRF_TRUSTED_ORIGINS`, `DJANGO_SECRET_KEY`; production settings enable secure cookies, HSTS and SSL redirect and refuse non-PostgreSQL databases.
* Serve `/static/` from `STATIC_ROOT`. **Do not** expose `MEDIA_ROOT`: files are served through authenticated views.
* Install Chromium on the server for PDFs. Give gunicorn enough timeout for 4-document exports.
* Backups: `scripts/backup_db.sh /var/backups/itg` (pg_dump + media archive) from cron.
* Create the first administrator with `createsuperuser`, then register institutions via `/accounts/register/` or the admin site.

## Offline/sandbox note
`scripts/sandbox_env.sh` is only for environments without PyPI access (Django cloned from GitHub into `.deps/`, SQLite via `DATABASE_URL`).
