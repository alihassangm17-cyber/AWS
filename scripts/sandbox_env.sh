# Source this in the offline sandbox where PyPI is blocked and Django was
# cloned into .deps/ from GitHub. Not needed on a normal machine.
D="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export PYTHONPATH="$D/.deps/django:$D/.deps/asgiref:$D/.deps/sqlparse:$D/.deps/pypdf:$D"
export DATABASE_URL="sqlite:///$D/db.sqlite3"
export CHROMIUM_PATH="$(ls -d /inner_container/opt/playwright/chromium_headless_shell-*/chrome-headless-shell-linux64/chrome-headless-shell 2>/dev/null | head -1)"
export FAST_HASHER=1
