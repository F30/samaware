SOURCE_DIR ?= src
TESTS_DIR ?= tests

.PHONY: build run test lint clean

build: pyproject.toml $(SOURCE_DIR)
	uv build --out-dir dist

run:
	DJANGO_SETTINGS_MODULE=pretalx.settings uv run django-admin runserver

test:
	DJANGO_SETTINGS_MODULE=pretalx.settings uv run pytest $(TESTS_DIR)

lint:
	uv run ruff check $(SOURCE_DIR) $(TESTS_DIR)
	uv run ty check $(SOURCE_DIR) $(TESTS_DIR)

format:
	uv run ruff check --fix $(SOURCE_DIR) $(TESTS_DIR)
	uv run ruff format $(SOURCE_DIR) $(TESTS_DIR)

clean:
	rm -rf dist
