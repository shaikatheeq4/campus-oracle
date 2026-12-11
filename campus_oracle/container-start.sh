#!/bin/sh
set -eu

# Some hosts mount the persistent volume as root. The web process runs as oracle.
if [ "$(id -u)" -eq 0 ]; then
  chown -R oracle:oracle /app/data
  set -- setpriv --reuid oracle --regid oracle --init-groups -- "$@"
fi

exec "$@"
