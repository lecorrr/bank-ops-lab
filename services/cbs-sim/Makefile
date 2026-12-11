VERSION := $(shell sed -n 's/^version = "\(.*\)"/\1/p' pyproject.toml)
IMAGE ?= localhost/bankops/cbs-sim

.PHONY: check lint types test image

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

image:
	podman build -t $(IMAGE):$(VERSION) -f Containerfile .
