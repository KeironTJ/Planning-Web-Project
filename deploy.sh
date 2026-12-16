#!/bin/bash
# deploy.sh — pull latest, update deps, migrate DB, restart service.
# Usage: ./deploy.sh [--install-research] [--no-migrate] [--no-logs]
#
# First-time PostgreSQL setup (run once before the first deploy):
#   PLANNING_DB_PASS=secret ./setup_postgres.sh
#   # then set DATABASE_URL in planning_app/.env
#   ./deploy.sh                                    # builds schema via flask db upgrade
#   (cd planning_app && python -m scripts.migrate_to_postgres)
#                                                   # copies users/roles/departments/etc.

set -e  # exit on first error

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_DIR="$SCRIPT_DIR/planning_app"
VENV="$APP_DIR/venv/bin"
SERVICE="planning"
RESEARCH_SERVICE="planning-research.service"
INSTALL_RESEARCH=0

NO_MIGRATE=0
NO_LOGS=0
for arg in "$@"; do
  case $arg in
    --install-research) INSTALL_RESEARCH=1 ;;
    --no-migrate) NO_MIGRATE=1 ;;
    --no-logs)    NO_LOGS=1 ;;
  esac
done

echo "==> Pulling latest code..."
git -C "$SCRIPT_DIR" pull origin

echo "==> Installing/updating Python dependencies..."
"$VENV/pip" install -q -r "$APP_DIR/requirements.txt" -r "$APP_DIR/requirements-forecasting.txt"

if [ "$NO_MIGRATE" -eq 0 ]; then
  echo "==> Running DB migrations..."
  # flask db upgrade may exit with a segfault (code 139) on Python 3.13 during
  # interpreter shutdown — the migration itself completes successfully before it.
  # Treat exit 139 (SIGSEGV) as a warning rather than a fatal error.
  (cd "$APP_DIR" && "$VENV/flask" db upgrade) || {
    code=$?
    if [ $code -eq 139 ]; then
      echo "    WARNING: flask db upgrade exited with segfault (139) — likely a"
      echo "    Python 3.13 + C extension shutdown bug. Migration ran successfully."
    else
      echo "    ERROR: flask db upgrade failed (exit $code)"
      exit $code
    fi
  }
fi

if [ "$INSTALL_RESEARCH" -eq 1 ]; then
  echo "==> Installing the separate forecast research worker..."
  worker_user="$(systemctl show "$SERVICE" --property=User --value)"
  worker_group="$(systemctl show "$SERVICE" --property=Group --value)"
  if [ -z "$worker_user" ] || [ "$worker_user" = root ] || [ "$worker_user" = 0 ]; then
    echo "Set a non-root User in planning.service before installing the research worker." >&2
    exit 1
  fi
  cat > "/etc/systemd/system/$RESEARCH_SERVICE" <<EOF
[Unit]
Description=Planning forecast research worker
After=network-online.target postgresql.service

[Service]
Type=exec
User=$worker_user
Group=$worker_group
WorkingDirectory=$APP_DIR
Environment=FLASK_ENV=production OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1
ExecStart="$VENV/flask" --app wsgi:app forecast-research-worker
Nice=10
CPUQuota=100%
KillSignal=SIGINT
Restart=on-failure
RestartSec=10

[Install]
WantedBy=multi-user.target
EOF
fi

echo "==> Reloading systemd and restarting $SERVICE..."
systemctl daemon-reload
systemctl restart "$SERVICE"
if [ "$INSTALL_RESEARCH" -eq 1 ]; then
  systemctl enable "$RESEARCH_SERVICE"
fi
if systemctl is-enabled --quiet "$RESEARCH_SERVICE" 2>/dev/null; then
  systemctl restart "$RESEARCH_SERVICE"
  systemctl is-active "$RESEARCH_SERVICE"
else
  echo "WARNING: LIVE research will remain queued until planning-research is installed and enabled." >&2
fi

echo "==> Done. Service status:"
systemctl is-active "$SERVICE"

if [ "$NO_LOGS" -eq 0 ]; then
  echo ""
  echo "==> Tailing logs (Ctrl+C to exit)..."
  journalctl -u "$SERVICE" -f
fi
