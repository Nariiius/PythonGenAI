#!/bin/sh
set -eu

docker compose up -d --build
docker compose exec -T app python -m scripts.verify_flow
