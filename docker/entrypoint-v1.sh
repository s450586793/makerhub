#!/bin/sh
set -e

if [ "$#" -eq 0 ]; then
  set -- app
fi

case "$1" in
  app)
    export MAKERHUB_PROCESS_ROLE="${MAKERHUB_PROCESS_ROLE:-app}"
    python -m makerhub check-deploy
    exec python -m makerhub "$@"
    ;;
  worker)
    export MAKERHUB_PROCESS_ROLE="${MAKERHUB_PROCESS_ROLE:-worker}"
    python -m makerhub check-deploy
    exec python -m makerhub "$@"
    ;;
  migrate-db)
    python -m makerhub check-deploy
    exec python -m makerhub "$@"
    ;;
  healthcheck)
    exec python -m makerhub "$@"
    ;;
  *)
    exec "$@"
    ;;
esac
