.PHONY: check lint types test

## Everything the pipeline runs.
check: lint types test

lint:
	uv run --locked ruff format --check src tests
	uv run --locked ruff check src tests

types:
	uv run --locked mypy src tests

test:
	uv run --locked coverage run -m pytest
	uv run --locked coverage report
