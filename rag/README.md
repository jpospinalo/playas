# ATLAS — RAG

Sistema agéntico de apoyo para la orientación normativa y jurisprudencial sobre
playas en Colombia (dominio público marítimo-terrestre). Este directorio
contiene el servicio RAG: API FastAPI + agente LangGraph + frontend Next.js +
infraestructura ECS Fargate.

Para la ingestión de documentos (PDF → Markdown → chunks enriquecidos →
ChromaDB) ver [`../ingesta/README.md`](../ingesta/README.md). Son proyectos
Python `uv` independientes; Bun se utiliza únicamente en el frontend del
workspace RAG. Ver el [`README.md` raíz](../README.md) para el mapa completo.

---

Para consultar o evaluar la colección, seguir la
[guía de uso de Gold A](docs/DESPLIEGUE.md#usar-gold-a-en-atlas).

## Empezar aquí

Desde `rag/`, usar Python 3.12 y uv 0.13.4 (perfil de CI). Consultar la
[política de locks y controles locales](../CONTRIBUTING.md#controles-locales).
El constructor del paquete está fijado en `backend/pyproject.toml`; el lock
de dependencias no fija por sí solo todas las transitivas de construcción.

```bash
make install              # comprobar lock e instalar sin regenerarlo
UV_FROZEN=1 make test      # pruebas unitarias
UV_FROZEN=1 make lint      # Ruff
```

### Configuración local

Desde `rag/`, copiar `.env.example` a `.env` si aún no existe. Configurar
`JWT_SECRET_KEY` y solicitar al responsable del entorno los endpoints de ChromaDB
y Ollama y la credencial del proveedor LLM. Para Gold A, seguir los
[perfiles de conexión y procedencia](docs/DESPLIEGUE.md#perfiles-de-gold-a).
Mantener `.env` fuera de Git y usar `NEXT_PUBLIC_*` solo para valores
que pueden llegar al navegador.

El ejemplo usa SQLite en `rag/data/atlas.db`. La inicialización crea la carpeta
si falta. El registro público está deshabilitado por defecto. Para crear la
primera cuenta en tu archivo SQLite, ejecutar desde `rag/`:

```bash
UV_FROZEN=1 uv run python -m rag.api.create_user --email ana@ejemplo.test
```

La contraseña se pide en la terminal y debe tener entre 8 y 1.024 caracteres.
Añadir `--role super-admin` si necesitas probar el panel de administración con
esa base local. Para entornos compartidos, solicitar una cuenta habilitada al
responsable. Compose y ECS usan PostgreSQL.

`make app` usa ChromaDB y Ollama ya configurados. ChromaDB debe estar
disponible durante el arranque de la API.

```bash
UV_FROZEN=1 make app       # API local, puerto 8080
```

Para el frontend, usar Bun 1.3.13, declarado en el workspace.
Para desarrollo con `bun dev`, fijar `NEXT_PUBLIC_API_URL=http://localhost:8080`
en `rag/.env`; Next.js lo lee al arrancar. El valor vacío corresponde al
despliegue detrás de un proxy que enruta `/api`, no al servidor local de Next.
En otra terminal, desde `rag/`:

```bash
cd frontend
bun install --frozen-lockfile
bun run test
bun dev
```

Abrir `http://localhost:3000`, el origen permitido por CORS para el frontend de
desarrollo.

Con la API iniciada, `/api/health` comprueba el proceso y `/api/ready` el
grafo e índice BM25 del arranque y la conexión SQL. La preparación de la
colección y las comprobaciones de respuestas y citas se describen en la
[guía de uso](docs/DESPLIEGUE.md) y
las [pruebas de humo](docs/SMOKE_TESTS.md). Las pruebas de integración y la
evaluación con modelos requieren servicios; no forman parte de `make test`.

## Documentación

| Documento | Contenido |
|---|---|
| [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) | Arquitectura real del sistema: agente LangGraph, retriever híbrido, memoria, streaming SSE, auth JWT+SQL |
| [`docs/DESPLIEGUE.md`](docs/DESPLIEGUE.md) | Uso de Gold A, conexión del RAG y despliegue con Docker Compose |
| [`docs/PRODUCT.md`](docs/PRODUCT.md) | Producto: usuarios, propósito, personalidad de marca |
| [`docs/DESIGN.md`](docs/DESIGN.md) | Especificación prescriptiva del sistema de diseño ("Bioluminiscencia"): color, tipografía, componentes — el objetivo a implementar |
| [`docs/SCRIPTS.md`](docs/SCRIPTS.md) | Scripts operacionales: despliegue, SageMaker, utilidades ChromaDB, [evaluación del RAG con RAGAS](docs/SCRIPTS.md#evaluación-del-rag) |
| [`evaluation/README.md`](evaluation/README.md) | Evaluación offline: aporte de la rama de evaluación, herramientas, cifras y resultados versionados; las corridas anteriores están en [`evaluation/HISTORICO.md`](evaluation/HISTORICO.md) |
| [`docs/SMOKE_TESTS.md`](docs/SMOKE_TESTS.md) | Pruebas de humo contra un despliegue real |
| [`docs/TRABAJO_RAMA_EVALUACION.md`](docs/TRABAJO_RAMA_EVALUACION.md) | Registro del trabajo de la rama de evaluación y recuperación: cronología, cambios por componente, resultados, decisiones y verificación |
| [`frontend/README.md`](frontend/README.md) | Inventario del frontend tal como está implementado: stack, rutas, componentes, hooks |
| [`infrastructure/README.md`](infrastructure/README.md) | Infraestructura ECS Fargate (Terraform) |

## Estructura

```
rag/
├── backend/rag/     # Paquete Python: API + agente (ver ARCHITECTURE.md)
├── frontend/        # Next.js 16 / React 19 (bun)
├── infrastructure/  # Terraform: ECS Fargate, ALB, ECR, EFS
├── docker/           # Dockerfiles + nginx.conf
├── evaluation/       # Evaluación RAGAS + diagnósticos offline reproducibles (RRF, cobertura de citas)
├── scripts/          # Ops one-offs (Docker install, SageMaker, pruebas de carga)
├── utils/            # CLI: conteo/limpieza ChromaDB, listado de modelos Gemini
├── tests/            # unit/ + integration/
└── docker-compose.yml
```
