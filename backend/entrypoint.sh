#!/bin/sh
set -e

python manage.py wait_for_services --timeout "${WAIT_TIMEOUT:-240}"

python manage.py seed_graph --if-empty

# threaded workers so a long streamed answer doesn't block other requests; long timeout for CPU inference
exec gunicorn config.wsgi:application \
  --bind 0.0.0.0:8000 \
  --worker-class gthread \
  --workers "${GUNICORN_WORKERS:-2}" \
  --threads "${GUNICORN_THREADS:-8}" \
  --timeout "${GUNICORN_TIMEOUT:-300}" \
  --access-logfile - \
  --error-logfile -
