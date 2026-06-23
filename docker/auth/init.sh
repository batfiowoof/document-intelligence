#!/bin/sh
# Runs after GoTrue has created the `auth` schema. Waits for `auth.users` to
# exist, then applies the signup trigger (0003 — its trigger attach is guarded on
# the auth schema existing, which only happens once GoTrue has migrated) plus the
# team migrations (0010–0012). All are idempotent, so this is safe on both a fresh
# DB volume (where initdb already ran them) and a pre-existing one.
set -e
DSN="postgres://postgres:postgres@db:5432/postgres"

echo "auth-init: waiting for GoTrue to create auth.users..."
until [ "$(psql "$DSN" -tAc "select to_regclass('auth.users')" 2>/dev/null)" = "auth.users" ]; do
  sleep 2
done

echo "auth-init: applying signup trigger + team migrations..."
for f in 0003_auth 0010_org_roles 0011_invitations 0012_collection_visibility; do
  psql "$DSN" -v ON_ERROR_STOP=1 -f "/migrations/$f.sql"
done

echo "auth-init: done."
