NETWORK := support-agent
APP := docker compose
PROVIDER := docker compose --file provider/compose.yaml

.PHONY: up down reset-db check network

# Start everything and wait until it is healthy. Safe to repeat.
# --no-recreate: a changed file must not silently replace the provider's
# container, because its records exist only in memory.
up: .env network
	$(PROVIDER) up --detach --wait --no-recreate
	$(APP) up --detach --wait

# Stop the app. The data stays, and the provider keeps running.
down:
	$(APP) down

# Delete the local database and start an empty one. The provider is not touched.
reset-db: network
	$(APP) down --volumes
	$(APP) up --detach --wait

check:
	uv run ruff check .
	uv run ruff format --check .
	uv run pytest

# Local settings. Made once, never overwritten.
.env:
	cp .env.example .env

network:
	@docker network inspect $(NETWORK) >/dev/null 2>&1 || docker network create $(NETWORK)
