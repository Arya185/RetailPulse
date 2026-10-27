.PHONY: setup test lint fmt health reference dashboard

setup:
	uv venv --python 3.12 .venv
	uv pip install --python .venv/bin/python -e ".[dev,dashboard]"

test:
	.venv/bin/python -m pytest tests/unit

lint:
	.venv/bin/ruff check .

fmt:
	.venv/bin/ruff format .

health:
	.venv/bin/retailpulse health

reference:
	.venv/bin/retailpulse analytics export-reference

dashboard:
	.venv/bin/streamlit run dashboard/app.py
