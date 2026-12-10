# Guía de uso y despliegue — ATLAS RAG

Stack: FastAPI + Next.js + PostgreSQL + Nginx, orquestado con Docker Compose.
Servicios externos requeridos: ChromaDB y Ollama (embeddings), normalmente en
EC2. Para desarrollo sin AWS, el mismo `docker-compose.yml` puede levantar
ChromaDB y Ollama en local con el perfil `local` — ver
[§8](#8-desarrollo-local-sin-aws-perfil-local).

Para desplegar la versión estable en AWS Academy, sigue la [guía de
`main` por Session Manager](https://github.com/jpospinalo/playas/blob/main/rag/infrastructure/README.md#desplegar-desde-un-bastion).
Para ECS en desarrollo, consulta la [guía de infraestructura de tu
rama](../infrastructure/README.md). La [arquitectura del sistema](ARCHITECTURE.md)
describe los dos entornos.

Para ejecutar el backend y el frontend directamente, seguir la
[configuración local y la creación de la primera cuenta](../README.md#configuración-local).

## Usar Gold A en ATLAS

Para consultar o evaluar desde la aplicación, pedir al responsable del
entorno la URL y una cuenta habilitada. Confirmar que el backend de esa URL
usa la colección `rag_playas_gold_a_cc7bf44b54a9` y el
[perfil de embeddings de Gold A](../../data/chroma-releases/README.md#perfil-y-lectura-vectorial).
Iniciar sesión con el correo y la contraseña de esa cuenta. Hacer una consulta
con evidencia conocida, como qué establece el artículo 166 del Decreto Ley 2324
sobre las playas marítimas. Revisar la respuesta y el pasaje citado.

Para ejecutar un RAG propio, seguir la
[configuración de Gold A](#conectar-el-rag-a-gold-a). El responsable del
entorno puede [verificar la colección existente](../../data/chroma-releases/README.md#verificar-una-colección-existente)
o recuperarla desde el paquete versionado.

## Conectar el RAG a Gold A

Usa el paquete Gold A correspondiente a la copia desde la que ejecutas
ATLAS. Solicita los endpoints autorizados de Chroma y Ollama y las credenciales
del proveedor LLM. Para una evaluación, registra el commit, la entrega Gold y
el modelo de generación utilizados.

En el despliegue en AWS, Chroma y Ollama usan IP privadas y sus APIs solo
admiten al backend y al bastion acreditados. Seguir el
[contrato de acceso y operación](../infrastructure/README.md#red-privada-y-migraciones).
La conexión desde otro equipo requiere una sesión en el bastion o un túnel
autorizado; no abrir las APIs al público para que este ejemplo funcione.
El desarrollo con servicios locales conserva `localhost` y no exige AWS.

### Perfiles de Gold A

**Conexión básica:** seleccionar `CHROMA_COLLECTION` y el modelo de embeddings
correctos permite recuperación general sobre Gold A. Esto no activa por sí
solo la resolución documental ni la selección normativa: requieren además
la procedencia verificada del mismo snapshot.

**Perfil optativo con procedencia:** configurar `LEGAL_RESOLUTION_PROVENANCE_PATH`
con la ruta legible de `PROCEDENCIA_GOLD_A.json` del paquete usado y
`LEGAL_RESOLUTION_PROVENANCE_SHA256` con el hash publicado en su `manifest.json`.
El backend verifica los cuerpos, metadata e IDs del snapshot antes de habilitar
ese contexto. La capacidad y sus límites se describen en
[Arquitectura](ARCHITECTURE.md#2-agente-rag-langgraph).

En ECS, `legal_resolution_enabled` conserva el valor **false** por defecto.
El contexto de imagen que prepara `infrastructure/scripts/push_images.sh`
incluye la procedencia; al habilitar expresamente la variable, Terraform fija
su ruta y hash. Véanse [la configuración de ECS](../infrastructure/ecs.tf) y
[su variable de activación](../infrastructure/variables.tf).

El Docker Compose estándar y `docker/Dockerfile.backend` no montan ni incluyen
esa procedencia. Para usar el perfil optativo en ese entorno, el responsable
debe suministrar el archivo de solo lectura y las dos variables; añadirlas al
entorno sin que exista la ruta no basta. Esta guía no cambia Compose ni activa
la capacidad. El registro `legal_resolution_state=snapshot_verified` confirma
su habilitación al arrancar; `/api/ready` comprueba grafo, BM25 y SQL y no
sustituye ese control. Confirmar ambos datos antes de atribuir resultados al
perfil optativo.

---

## Requisitos previos

- Docker ≥ 24 y Docker Compose v2
- Acceso a los servicios EC2 de ChromaDB y Ollama
- API key de OpenAI (u OpenRouter / Google Gemini como alternativa)
- Colección Gold A preparada por el responsable del entorno. El
  [paquete versionado](../../data/chroma-releases/README.md#paquetes)
  permite recuperarla con los vectores existentes.

---

## 1. Clonar el repositorio y ubicarse en `rag/`

Usa `main` para la versión estable. Para probar cambios en desarrollo,
usa `corpus` o la rama de trabajo correspondiente.

```bash
git clone --branch main --single-branch https://github.com/jpospinalo/playas.git
cd playas/rag
```

---

## 2. Configurar variables de entorno

Copiar el archivo de ejemplo y editarlo:

```bash
cp .env.example .env
```

Valores obligatorios a definir:

```env
# ── Servicios externos autorizados, accesibles desde el backend ──────────────
CHROMA_HOST=<IP-privada-o-destino-local-autorizado-ChromaDB>
CHROMA_PORT=8000
CHROMA_COLLECTION=rag_playas_gold_a_cc7bf44b54a9

OLLAMA_BASE_URL=http://<IP-privada-o-destino-local-autorizado-Ollama>:11434
OLLAMA_EMBEDDING_MODEL=embeddinggemma:latest

# ── LLM (prioridad: OpenAI → OpenRouter → Gemini) ────────────────────────────
OPENAI_API_KEY=sk-...
# OPENAI_MODEL=gpt-5.4-mini  # Opcional: descomentar para fijar el modelo del entorno.

# ── Base de datos ─────────────────────────────────────────────────────────────
# Docker Compose usa PostgreSQL automáticamente; no cambiar DATABASE_URL.
POSTGRES_PASSWORD=<contraseña-segura>

# ── Autenticación JWT ─────────────────────────────────────────────────────────
# Generar con: python3 -c "import secrets; print(secrets.token_hex(32))"
JWT_SECRET_KEY=<clave-aleatoria-larga>

# ── Frontend ──────────────────────────────────────────────────────────────────
# Dejar vacío para que el frontend use rutas relativas (/api/...) a través de nginx.
NEXT_PUBLIC_API_URL=
```

Usar en `CHROMA_HOST` el nombre o IP sin esquema, y en `OLLAMA_BASE_URL` la
URL del servicio con esquema y puerto. Con Compose, las direcciones deben
ser accesibles desde el contenedor del backend y estar autorizadas por el
responsable. Un túnel limitado a `127.0.0.1` del host no queda accesible
automáticamente dentro de Compose: acordar la ruta del contenedor sin abrir
las APIs ni el túnel a Internet. `localhost` en esa configuración apunta al
propio contenedor. Completar las credenciales del
proveedor elegido y retirar del archivo local las claves de ejemplo. Si se
omite la variable del modelo, se aplica el valor de
[`backend/rag/config.py`](../backend/rag/config.py). Las asignaciones explícitas
se conservan al actualizar.

> **Nota:** `NEXT_PUBLIC_API_URL` debe quedar vacío (no `http://localhost:8080` ni `/api`)
> cuando se despliega con Docker Compose. El frontend construye URLs como
> `${API_URL}/api/query`; con valor vacío resultan en `/api/query`, que nginx
> enruta correctamente al backend.

---

## 3. Comprobar la colección y el modelo

Para un entorno ya preparado, usar la
[verificación de Gold A en modo de lectura](../../data/chroma-releases/README.md#verificar-una-colección-existente)
con los mismos endpoints configurados en el backend. Esperar
`REUSED_VERIFIED`, 5.862 registros y `Chroma_writes: 0`.
Si falta la colección, el responsable puede
[restaurar el paquete](../../data/chroma-releases/README.md#restaurador-del-despliegue).

---

## 4. Construir y levantar el stack

```bash
cd /ruta/al/repositorio/rag
docker compose up -d --build
```

Docker Compose levanta cuatro servicios:

| Servicio    | Descripción                          | Puerto interno |
|-------------|--------------------------------------|----------------|
| `postgres`  | Base de datos PostgreSQL             | 5432           |
| `backend`   | API FastAPI (uvicorn)                | 8080           |
| `frontend`  | Next.js (producción)                 | 3000           |
| `nginx`     | Reverse proxy — entrada pública      | **80**         |

La app queda disponible en `http://<IP-o-dominio-del-servidor>`.

---

## 5. Verificar el estado

```bash
# Estado de los contenedores
docker compose ps

# Logs en tiempo real
docker compose logs -f

# Health del backend
curl -fsS http://localhost/api/health
curl -fsS http://localhost/api/ready
```

Todos los servicios deben mostrar `(healthy)` o `Up`.
Una vez disponible el backend, realizar la
[consulta de comprobación](#usar-gold-a-en-atlas). Las
[pruebas de humo](SMOKE_TESTS.md) describen la comprobación por API.

---

## 6. Operaciones frecuentes

### Reiniciar un servicio sin reconstruir

```bash
docker compose restart backend
docker compose restart frontend
```

### Reconstruir un solo servicio (tras cambios en código o `.env`)

```bash
docker compose up -d --build backend
docker compose up -d --build frontend
```

> Reconstruir el frontend es necesario cuando se cambia `NEXT_PUBLIC_API_URL`
> u otras variables `NEXT_PUBLIC_*`, ya que se hornean en el bundle en tiempo de build.

### Ver logs de un servicio

```bash
docker compose logs -f backend
docker compose logs -f frontend
```

### Detener el stack

```bash
docker compose down          # detiene y elimina contenedores (conserva volúmenes)
docker compose down -v       # elimina también el volumen de PostgreSQL
```

---

## 7. Solución de problemas frecuentes

| Síntoma | Causa | Solución |
|---------|-------|----------|
| Backend sin conexión a ChromaDB | Host o puerto inaccesible | Verificar destino, conectividad y logs antes de importar datos |
| `/api/ready` no indica disponibilidad | Base de datos sin respuesta, grafo sin compilar o índice BM25 vacío | Revisar el detalle de readiness y la colección seleccionada |
| `NetworkError` al consultar en la app | `NEXT_PUBLIC_API_URL` apunta a `localhost:8080` | Dejarlo vacío y reconstruir el frontend |
| `{"detail":"Not Found"}` en consultas | `NEXT_PUBLIC_API_URL=/api` genera rutas duplicadas (`/api/api/...`) | Dejarlo vacío y reconstruir el frontend |
| Corpus vacío o sin fuentes recuperables | Colección vacía o distinta de la esperada | Comprobar destino y conteo de la entrega; no iniciar una ingesta para diagnosticarlo |

---

## 8. Desarrollo local sin AWS (perfil `local`)

Para probar la app completa en una máquina de desarrollo, sin depender de las
EC2 de ChromaDB/Ollama de `vector-infraestructura/` ni de ECS. El mismo
`docker-compose.yml` agrega, detrás del perfil `local`, las imágenes oficiales
de ChromaDB (`chromadb/chroma:1.3.5`) y Ollama (`ollama/ollama:0.40.13`) —
las mismas versiones que usa el despliegue AWS, ver
[`vector-infraestructura/README.md`](../../vector-infraestructura/README.md).
`postgres`, `backend`, `frontend` y `nginx` no cambian.

Este perfil arranca el modelo de embeddings y una colección Chroma **vacía**:
sirve para probar que la app levanta, el login/registro, el frontend y
`/api/health` y `/api/ready`. Las consultas RAG no tendrán fuentes reales
hasta que el desarrollador ingeste documentos o restaure un paquete
versionado contra ese Chroma local (ver
[`data/chroma-releases/README.md`](../../data/chroma-releases/README.md)).
Sigue haciendo falta una API key de OpenAI, OpenRouter o Gemini: el perfil
`local` solo reemplaza ChromaDB y Ollama, no el proveedor del LLM.

### Variables en `.env`

```env
CHROMA_HOST=chroma
CHROMA_PORT=8000
CHROMA_COLLECTION=rag_playas        # o el nombre que prefieras para local

OLLAMA_BASE_URL=http://ollama:11434
OLLAMA_EMBEDDING_MODEL=embeddinggemma:latest
```

### Levantar el stack

```bash
docker compose --profile local up -d --build
```

Además de los cuatro servicios habituales, esto levanta:

| Servicio      | Descripción                                              |
|---------------|-----------------------------------------------------------|
| `chroma`      | ChromaDB local, persistente en el volumen `chroma_data`   |
| `ollama`      | Ollama local, persistente en el volumen `ollama_data`     |
| `chroma-init` | Job de un solo uso: crea `CHROMA_COLLECTION` vacía         |
| `ollama-pull` | Job de un solo uso: descarga `embeddinggemma:latest`       |

`backend` no espera explícitamente a `chroma-init` ni a `ollama-pull`: si
arranca antes de que la colección exista, falla y `restart: unless-stopped`
lo reintenta hasta que `chroma-init` termina. Es normal verlo reiniciar una
o dos veces la primera vez; confirmar con `docker compose ps` y
`docker compose logs -f backend` que queda `Up (healthy)`.

### Apagar y limpiar

```bash
docker compose --profile local down       # conserva chroma_data y ollama_data
docker compose --profile local down -v    # también los borra (hay que repetir
                                           # chroma-init/ollama-pull al volver a subir)
```
