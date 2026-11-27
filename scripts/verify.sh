#!/bin/sh
set -eu

cd "$(dirname "$0")/.."
verify_dir=$(mktemp -d "${TMPDIR:-/tmp}/gold-verify.XXXXXXXX")
suffix=$(printf '%s' "${verify_dir##*.}" | tr '[:upper:]' '[:lower:]')
project="gold-verify-$suffix"

compose() {
    docker compose -p "$project" -f docker-compose.yml -f ops/verify.compose.yml "$@"
}

cleanup() {
    status=$?
    compose down --volumes --remove-orphans || status=1
    rmdir "$verify_dir" || status=1
    exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

compose up -d --build --wait --wait-timeout 150
compose exec -T app python -m scripts.verify_flow
