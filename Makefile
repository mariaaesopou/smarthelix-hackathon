# SmartHelix: start, load and stop the whole project with Docker Compose.
#
#   make up      build and start everything (the first build takes a few minutes)
#   make down    stop everything; the data stays
#   make demo    from an empty machine: up, seed, import every source, compute the ML results
#
# Needs only Docker (with Compose) and make. Nothing else is installed by hand.
# Put GEMI_API_KEY in .env first if you want the GEMI registry source (see README.md).

# Git Bash on Windows would rewrite paths such as /seeds/... passed to docker exec.
export MSYS_NO_PATHCONV=1

COMPOSE  = docker compose
PIPELINE = $(COMPOSE) --profile tools run --rm pipeline python -m pipeline

# Companies per GEMI import. The default of 2000 takes about 30 minutes.
GEMI_MAX ?= 200

.DEFAULT_GOAL := help
.PHONY: help up down restart logs ps seed sync live live-freelancer live-osm live-gemi ml ml-force demo test reset

help:
	@echo make up            build and start everything
	@echo make down          stop everything, the data stays
	@echo make restart       down, then up
	@echo make logs          follow the container logs
	@echo make ps            show the containers
	@echo make seed          load the 2000 synthetic profiles
	@echo make sync          import the two mock sources
	@echo make live          import Freelancer, OpenStreetMap and GEMI, all real data
	@echo make ml            compute similar profiles, partners and clusters
	@echo make demo          everything above, from an empty machine
	@echo make test          run the pipeline tests, never on demo data
	@echo make reset CONFIRM=yes   delete ALL data and containers

up:
	$(COMPOSE) up --build -d --wait
	@echo Web http://localhost:5173   API docs http://localhost:3000/docs

down:
	$(COMPOSE) down

restart: down up

logs:
	$(COMPOSE) logs -f --tail=50

ps:
	$(COMPOSE) ps

# Loads the seeds only into an EMPTY database (db/seeds/load.sh skips otherwise): on a loaded one they
# would add the planted duplicate pairs back as unmerged profiles.
seed:
	$(COMPOSE) exec -T postgres bash /seeds/load.sh

sync:
	$(PIPELINE) etl --source source_a --mode full
	$(PIPELINE) etl --source source_b --mode full

live: live-freelancer live-osm live-gemi

live-freelancer:
	$(PIPELINE) etl --source freelancer --mode full

live-osm:
	$(PIPELINE) etl --source osm --mode full

# Needs GEMI_API_KEY in .env; without it this stops at once (exit 65) and nothing else is affected.
live-gemi:
	$(COMPOSE) --profile tools run --rm -e GEMI_MAX_COMPANIES=$(GEMI_MAX) pipeline python -m pipeline etl --source gemi --mode full

# Recomputes only what is out of date. The worker also starts it by itself about a minute after an import.
ml:
	$(PIPELINE) ml

ml-force:
	$(PIPELINE) ml --force

# A missing GEMI key must not stop the rest of the demo setup, so that step may fail.
demo: up seed sync live-freelancer live-osm
	-$(MAKE) live-gemi
	$(MAKE) ml

# These tests write to the RUNNING database: do not run them on data you want to keep.
test:
	@echo Running against the running database. Do not do this on demo data.
	$(COMPOSE) --profile tools run --rm pipeline python -m pytest -p no:cacheprovider -q

# Deletes every volume, so the database is gone too. It asks for CONFIRM=yes.
reset:
ifeq ($(CONFIRM),yes)
	$(COMPOSE) down -v
else
	@echo reset deletes ALL data. If you mean it, run: make reset CONFIRM=yes
endif
