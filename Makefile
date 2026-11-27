.PHONY: up down reset-demo verify test web-test eval lint trace run-due gc backup

up:
	docker compose up -d --build

down:
	docker compose down

reset-demo:
	docker compose down --volumes --remove-orphans

verify:
	./scripts/verify.sh

test:
	docker compose run --build --rm --no-deps checks python -m pytest -q -m "not live_llm and not real_adapters"

web-test:
	node --test tests/web/dashboard.test.cjs

eval:
	docker compose run --build --rm --no-deps checks python -m pytest -q tests/integration/test_assignment_evaluation.py

lint:
	docker compose run --build --rm --no-deps checks python -m ruff check .

trace:
	@test -n "$(USER)" || (echo "usage: make trace USER=<user-id>" >&2; exit 2)
	docker compose exec -T app python -m scripts.trace_user "$(USER)" --log-file /app/logs/app.jsonl

run-due:
	docker compose exec -T app python -m scripts.demo run-due $(ARGS)

gc:
	docker compose exec -T app python -m scripts.demo gc $(ARGS)

backup:
	docker compose exec -T app python -m scripts.demo backup --output /app/backups/demo-backup.zip
