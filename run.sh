#!/usr/bin/env bash
set -euo pipefail

cd -- "$(dirname -- "${BASH_SOURCE[0]}")"

if (( $# > 1 )); then
    printf '사용법: %s [start|stop]\n' "$0" >&2
    exit 2
fi

case "${1:-start}" in
    start)
        docker compose config --quiet
        printf '기존 CSR 서비스를 종료합니다.\n'
        docker compose stop
        printf 'CSR 서비스를 빌드하고 시작합니다.\n'
        docker compose up --build -d --force-recreate --wait
        ;;
    stop)
        docker compose stop
        ;;
    *)
        printf '사용법: %s [start|stop]\n' "$0" >&2
        exit 2
        ;;
esac
