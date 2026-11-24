PYTHON ?= python3.12

setup:
	$(PYTHON) -m venv .venv
	. .venv/bin/activate && python -m pip install --upgrade pip
	. .venv/bin/activate && pip install -e .
	. .venv/bin/activate && pip install -r requirements-dev.txt

validate:
	heritage-short validate storyboard.json

plan:
	heritage-short plan storyboard.json

film:
	heritage-short film

assemble:
	heritage-short assemble

smoke-test:
	heritage-short smoke-test

test:
	python -m pytest -q

lint:
	ruff check .

typecheck:
	mypy src
