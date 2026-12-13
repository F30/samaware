SOURCE_DIR ?= src
TESTS_DIR ?= tests

.PHONY: build run test lint clean

build: pyproject.toml $(SOURCE_DIR)
	uv build --out-dir dist

run: src/samaware/static/samaware/vendor
	DJANGO_SETTINGS_MODULE=pretalx.settings uv run django-admin runserver

test:
	DJANGO_SETTINGS_MODULE=pretalx.settings uv run pytest $(TESTS_DIR)

lint:
	uv run ruff check $(SOURCE_DIR) $(TESTS_DIR) build_vendored.py
	uv run ty check $(SOURCE_DIR) $(TESTS_DIR) build_vendored.py

format:
	uv run ruff check --fix $(SOURCE_DIR) $(TESTS_DIR) build_vendored.py
	uv run ruff format $(SOURCE_DIR) $(TESTS_DIR) build_vendored.py

src/samaware/static/samaware/vendor:
	uv run ./build_vendored.py

clean:
	rm -rf dist
	rm -rf src/samaware/static/samaware/vendor
