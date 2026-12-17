#!/usr/bin/env bash
# Launch Label Studio for session-recording annotation.
# Serves videos straight off disk (no 150MB upload into the LS database).
set -euo pipefail
cd "$(dirname "$0")"

export LABEL_STUDIO_BASE_DATA_DIR="$PWD/label_studio_data"
export LOCAL_FILES_SERVING_ENABLED=true
export LOCAL_FILES_DOCUMENT_ROOT="$PWD/data"
# NOTE: Analytics, Sentry (server and browser) and the PyPI version check
# are all on by default. Empty DSNs disable Sentry.
export COLLECT_ANALYTICS=false
export SENTRY_DSN=""
export FRONTEND_SENTRY_DSN=""
export LATEST_VERSION_CHECK=false
# Stable key so login sessions survive a restart.
export SECRET_KEY="${SECRET_KEY:-senior-project-local-dev-key}"

exec .venv/bin/label-studio start --no-browser --internal-host localhost --port 8080 "$@"
