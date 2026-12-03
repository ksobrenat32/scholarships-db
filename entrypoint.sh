#!/bin/bash

set -e

# This script sets up the environment for the Django application inside a Docker container.

# Demo mode is opt-in only
DEMO=${DEMO:-False}
export DEMO

# If DEMO mode is enabled, we use SQLite for the database.
if [ "${DEMO,,}" = "true" ]; then
    echo "Running in DEMO mode."

    echo "Setting up the database..."
    python manage.py migrate --noinput

    echo "Loading initial data..."
    if ! python manage.py shell -c "from becas_sntsa.models import Seccion; raise SystemExit(0 if Seccion.objects.exists() else 1)"; then
        python manage.py loaddata initial_data.json
    fi

    # Create a superuser for testing
    echo "Creating superuser..."
    export DJANGO_SUPERUSER_USERNAME=admin
    export DJANGO_SUPERUSER_EMAIL=admin@example.com
    export DJANGO_SUPERUSER_PASSWORD=admin
    python manage.py createsuperuser --noinput

    # Create test users
    echo "Generating test users..."
    python manage.py generate_users
else
    echo "Running in production mode."
    # Get database configuration from environment variables
    DATABASE_TYPE="${DATABASE_TYPE:-postgresql}"
    export DATABASE_TYPE
    if [ "$DATABASE_TYPE" != "postgresql" ] && [ "$DATABASE_TYPE" != "sqlite" ]; then
        echo "Invalid DATABASE_TYPE. Expected 'postgresql' or 'sqlite', but got '$DATABASE_TYPE'."
        exit 1
    fi

    echo "Using database type: $DATABASE_TYPE"
    if [ "$DATABASE_TYPE" = "sqlite" ]; then
        echo "Using SQLite database."
        # Ensure the SQLite database file exists
        if [ ! -f /code/db.sqlite3 ]; then
            touch /code/db.sqlite3
        fi
    else
        echo "Using PostgreSQL database."
        POSTGRES_DB=${POSTGRES_DB:-scholarships_db}
        POSTGRES_USER=${POSTGRES_USER:-scholarships_user}
        POSTGRES_PASSWORD=${POSTGRES_PASSWORD:-scholarships_password}
        POSTGRES_HOST=${POSTGRES_HOST:-127.0.0.1}
        POSTGRES_PORT=${POSTGRES_PORT:-5432}

        # Wait for PostgreSQL to be ready
        echo "Waiting for PostgreSQL to start at $POSTGRES_HOST:$POSTGRES_PORT..."
        while ! pg_isready -h "$POSTGRES_HOST" -p "$POSTGRES_PORT" -U "$POSTGRES_USER"; do
            sleep 1
        done

        echo "PostgreSQL is ready."
        sleep 2  # Additional wait time to ensure PostgreSQL is fully ready
    fi

    echo "Applying database migrations..."
    python manage.py migrate --noinput

    echo "Loading initial data..."
    if ! python manage.py shell -c "from becas_sntsa.models import Seccion; raise SystemExit(0 if Seccion.objects.exists() else 1)"; then
        python manage.py loaddata initial_data.json
    fi
fi

echo "Collecting static files..."
python manage.py collectstatic --noinput

PORT=${PORT:-8000}
echo "Using port: $PORT"

# Run the application
# --preload imports settings once in the master: in demo mode SECRET_KEY is
# generated per process, and the workers must share it to validate sessions,
# CSRF tokens and email links.
echo "Starting the application..."
exec python -m gunicorn becas.wsgi:application --bind "0.0.0.0:$PORT" --workers 3 --threads 2 --preload