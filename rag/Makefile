.PHONY: install lint format format-check typecheck test test-cov test-integration \
	frontend-lint frontend-typecheck frontend-test frontend-build quality app frontend \
	create-admin clean help

install:  ## Instalar dependencias de todo el workspace (incluidas las de desarrollo)
	env -u UV_FROZEN uv lock --check --no-build --no-python-downloads --python 3.12
	uv sync --frozen --all-packages --group dev

lint:  ## Verificar errores de estilo y lógica con ruff
	uv run ruff check backend/rag/ tests/ evaluation/ scripts/ utils/

format:  ## Formatear código con ruff
	uv run ruff format backend/rag/ tests/ evaluation/ scripts/ utils/

format-check:  ## Verificar formato sin modificar archivos (usado en CI)
	uv run ruff format --check backend/rag/ tests/ evaluation/ scripts/ utils/

typecheck:  ## Verificar tipos con mypy
	uv run mypy backend/rag/ evaluation/ scripts/migrate_message_feedback_unique.py

test:  ## Ejecutar tests unitarios
	uv run pytest tests/unit/

test-cov:  ## Ejecutar tests con informe de cobertura
	uv run pytest tests/unit/ --cov=rag --cov-report=term-missing --cov-report=html

test-integration:  ## Ejecutar tests de integración (requiere servicios activos)
	uv run pytest tests/integration/ -m integration

frontend-lint:  ## Lint del frontend (eslint)
	cd frontend && bun run lint

frontend-typecheck:  ## Chequeo de tipos del frontend (tsc --noEmit)
	cd frontend && bun run typecheck

frontend-test:  ## Ejecutar tests unitarios del frontend (Vitest)
	cd frontend && bun run test

frontend-build:  ## Build de producción del frontend
	cd frontend && bun run build

quality:  ## Ejecutar checks de backend y frontend; el build genera artefactos locales
	$(MAKE) lint
	$(MAKE) format-check
	$(MAKE) typecheck
	$(MAKE) test
	$(MAKE) frontend-lint
	$(MAKE) frontend-typecheck
	$(MAKE) frontend-test
	$(MAKE) frontend-build

app:  ## Lanzar la API FastAPI
	uv run uvicorn rag.api.main:app --app-dir backend --reload --port 8080

frontend:  ## Lanzar el frontend Next.js
	cd frontend && bun run dev

create-admin:  ## Crear, sustituir o resetear la única cuenta admin (RNF-ADM-05). Uso: make create-admin EMAIL=admin@example.com
	uv run python -m scripts.create_admin $(EMAIL)

clean:  ## Eliminar artefactos generados
	find . -type d -name __pycache__ -exec rm -rf {} +
	find . -type d -name .pytest_cache -exec rm -rf {} +
	find . -type d -name htmlcov -exec rm -rf {} +
	find . -name "*.pyc" -delete
	find . -name ".coverage" -delete

help:  ## Mostrar esta ayuda
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) \
		| awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-20s\033[0m %s\n", $$1, $$2}'
