#!/bin/sh
set -e
# Apply migrations and (idempotently) seed the clinic's doctors before serving.
python manage.py migrate --noinput
if [ "${SEED_ON_START:-1}" = "1" ]; then
    python manage.py seed_clinic
fi
exec "$@"
