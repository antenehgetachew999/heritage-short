PYTHON ?= python3.12
STORYBOARD ?= storyboard.json
VENV_BIN := .venv/bin
CLI := $(VENV_BIN)/heritage-short

# Providers used for the real film (all local, $0, no API keys).
# Override on the command line, e.g. `make film MUSIC=fal` once FAL_KEY is set.
SPEECH ?= local
IMAGE ?= local
VIDEO ?= local
MUSIC ?= local
FILM_ENV := HERITAGE_SHORT_SPEECH_PROVIDER=$(SPEECH) \
            HERITAGE_SHORT_IMAGE_PROVIDER=$(IMAGE) \
            HERITAGE_SHORT_VIDEO_PROVIDER=$(VIDEO) \
            HERITAGE_SHORT_MUSIC_PROVIDER=$(MUSIC) \
            HERITAGE_SHORT_RUNS_JSONL=runs.jsonl

.PHONY: setup setup-local setup-web setup-mcp setup-all film radio-cut demo validate plan web mcp last-run test lint typecheck

## Core install (CLI, schema validation, FFmpeg assembly, tests).
setup:
	$(PYTHON) -m venv .venv
	$(VENV_BIN)/python -m pip install --upgrade pip
	$(VENV_BIN)/pip install -e .
	$(VENV_BIN)/pip install -r requirements-dev.txt

## Adds local model weights support (MMS-TTS Amharic, Kokoro, SD 1.5). Needed for `make film`.
setup-local: setup
	$(VENV_BIN)/pip install -e ".[local-tts,local-image]"

## Adds local Web Studio dependencies (FastAPI, Uvicorn).
setup-web: setup
	$(VENV_BIN)/pip install -e ".[web]"

## Adds MCP stdio server dependencies.
setup-mcp: setup
	$(VENV_BIN)/pip install -e ".[mcp]"


## ONE COMMAND: validate storyboard.json and build the final film (9:16 + 16:9) end to end.
film: validate
	$(FILM_ENV) $(CLI) export-final $(STORYBOARD)

## Phase 1 prototype: narration over placeholder music on a black screen.
radio-cut: validate
	$(FILM_ENV) HERITAGE_SHORT_IMAGE_PROVIDER=mock HERITAGE_SHORT_VIDEO_PROVIDER=mock $(CLI) film $(STORYBOARD)

## Same pipeline with offline mock providers (seconds, no model downloads) - for CI / quick checks.
demo:
	$(MAKE) film SPEECH=mock IMAGE=mock VIDEO=local MUSIC=local

validate:
	$(CLI) validate $(STORYBOARD)

plan:
	$(CLI) plan $(STORYBOARD)

## Launch the local Web Studio (requires `make setup-web` or `make setup-all`).
web:
	$(FILM_ENV) $(CLI) web

## Launch the stdio MCP server (requires `make setup-mcp` or `make setup-all`).
mcp:
	$(FILM_ENV) $(CLI) mcp

## Which tasks the last run regenerated (model calls) vs reused from cache. Used in the walkthrough.
last-run:
	$(VENV_BIN)/python scripts/last_run.py runs.jsonl

test:
	$(VENV_BIN)/python -m pytest -q

lint:
	$(VENV_BIN)/ruff check .

typecheck:
	$(VENV_BIN)/mypy src
