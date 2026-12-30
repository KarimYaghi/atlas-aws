# ATLAS — packaging targets (PHASE7_SPEC Section 7). `make start` is the product.

.PHONY: start dev stop down logs collect psql check

start:      ## build if needed, start the whole stack, open the UI
	docker compose up -d --wait
	open http://localhost:8080

dev:        ## Postgres + API in Docker, Vite native on the host (fast HMR)
	docker compose up -d --wait postgres migrate api
	cd web && npm run dev

stop:       ## stop containers, keep them around
	docker compose stop

down:       ## remove containers (data survives in the atlas-pgdata volume)
	docker compose down

logs:       ## follow api + web logs
	docker compose logs -f api web

collect:    ## run a collection inside the api container: make collect a=<alias>
	docker compose exec api atlas collect $(a)

psql:       ## psql into the stack's Postgres
	docker compose exec postgres psql -U atlas atlas

check:      ## full quality gate: python tests + lint + types, web lint + build
	uv run pytest
	uv run ruff check src tests
	uv run mypy src/atlas
	cd web && npm run ci
