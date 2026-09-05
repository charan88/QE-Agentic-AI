.RECIPEPREFIX := >

PYTHON ?= .venv/Scripts/python.exe
PIP ?= $(PYTHON) -m pip
APP_MODULE ?= backend.main:app
HOST ?= 127.0.0.1
PORT ?= 8000
DATABASE_URL ?= sqlite:///./data/qe_studio.db

.PHONY: install init-db test run ui-smoke clean

install:
>$(PIP) install -e ".[dev]"

init-db:
>$(PYTHON) -c "from backend.db import init_db; init_db(); print('Database initialized')"

test:
>pytest -q

run:
>$(PYTHON) -m uvicorn $(APP_MODULE) --host $(HOST) --port $(PORT) --reload

ui-smoke:
>npm run test:ui

clean:
>find . -type d -name __pycache__ -prune -exec rm -rf {} +
>find . -type f \( -name '*.pyc' -o -name '.coverage' \) -deletelete