# The pyproject floor assumes that the tests against RabbitMQ and Oracle ran, as they do in CI; a laptop
# without them is held to a lower floor instead of failing on skipped tests.
COVERAGE_FLAGS := $(if $(CI),,--fail-under=88)

.PHONY: check lint types test

## Everything the pipeline runs; RabbitMQ and Oracle tests skip locally unless TEST_* is set.
check: lint types test

lint:
	uv run --locked ruff format --check src tests
	uv run --locked ruff check src tests

types:
	uv run --locked mypy src tests

test:
	uv run --locked coverage run -m pytest
	uv run --locked coverage report $(COVERAGE_FLAGS)
