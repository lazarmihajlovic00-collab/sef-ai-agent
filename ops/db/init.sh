#!/bin/sh
# Runs once, when the database volume is empty. The app gets its own account that is not a superuser.
set -eu
psql -v ON_ERROR_STOP=1 -U postgres -v pw="$APP_DB_PASSWORD" <<'SQL'
create role sef_app login password :'pw';
create database sef owner sef_app;
SQL
