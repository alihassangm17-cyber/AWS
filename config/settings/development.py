from .base import *  # noqa: F401,F403
from .base import env, database_from_url

DEBUG = True
SECRET_KEY = env("DJANGO_SECRET_KEY") or "dev-only-insecure-key-do-not-use-in-production"
ALLOWED_HOSTS = ["localhost", "127.0.0.1", "testserver"]

# Postgres is the target database. SQLite is accepted ONLY in development/test
# (set DATABASE_URL=sqlite:///db.sqlite3) for machines without PostgreSQL.
if not env("DATABASE_URL"):
    DATABASES = {"default": database_from_url("postgres://itg:itg@localhost:5432/itg")}

PASSWORD_HASHERS = (
    ["django.contrib.auth.hashers.MD5PasswordHasher"] if env("FAST_HASHER") == "1" else
    ["django.contrib.auth.hashers.PBKDF2PasswordHasher"]
)
