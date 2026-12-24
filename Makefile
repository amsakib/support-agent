NETWORK := support-agent
APP := docker compose
PROVIDER := docker compose --file provider/compose.yaml
BOOTSTRAP := uv run --env-file .env python -m support_agent.bootstrap

# The tables first, then the processes that use them.
define START_APP
	$(APP) up --detach --wait postgres
	$(BOOTSTRAP)
	$(APP) up --detach --wait --build
endef

.PHONY: up down reset-db check network

# Start everything, wait until it is healthy, load the orders. Safe to repeat.
# --no-recreate: a changed file must not silently replace the provider's
# container, because its records exist only in memory.
up: .env network
	$(PROVIDER) up --detach --wait --no-recreate
	$(START_APP)

# Stop the app. The data stays, and the provider keeps running.
down:
	$(APP) down

# Delete the local database and load the orders again. The provider is not touched.
reset-db: .env network
	$(APP) down --volumes
	$(START_APP)

check:
	uv run ruff check .
	uv run ruff format --check .
	uv run pytest

# Local settings. Made once, never overwritten.
.env:
	cp .env.example .env

network:
	@docker network inspect $(NETWORK) >/dev/null 2>&1 || docker network create $(NETWORK)
