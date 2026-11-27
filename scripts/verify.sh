#!/bin/sh
set -eu

docker compose up -d --build

attempt=0
until docker compose exec -T app python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/readyz', timeout=2)"; do
	attempt=$((attempt + 1))
	if [ "$attempt" -ge 60 ]; then
		echo "API did not become ready within 60 seconds" >&2
		exit 1
	fi
	sleep 1
done

docker compose exec -T app python -m scripts.verify_flow
