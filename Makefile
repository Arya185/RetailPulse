.PHONY: setup test lint fmt health

setup:
	uv venv --python 3.12 .venv
	uv pip install --python .venv/bin/python -e ".[dev]"

test:
	.venv/bin/python -m pytest tests/unit

lint:
	.venv/bin/ruff check .

fmt:
	.venv/bin/ruff format .

health:
	.venv/bin/retailpulse health
