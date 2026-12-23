# Guía de uso y despliegue — ATLAS RAG

Stack: FastAPI + Next.js + PostgreSQL + Nginx, orquestado con Docker Compose.
Servicios externos requeridos: ChromaDB y Ollama (embeddings) en EC2.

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
usa la colección `rag_playas_gold_a_86418c3fce3d` y el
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

En ECS, la r5 exige la procedencia habilitada. Terraform toma del
manifiesto de la colección la huella del archivo y la fecha de corte
`2026-12-21`. El backend recibe el archivo desde su propia imagen.
El script de despliegue espera en el registro de la tarea activa
`legal_resolution_snapshot_verified records=5878` antes de completar.
Comprueba también `/api/ready` para confirmar la disponibilidad del servicio.

En Docker Compose estándar, suministra la procedencia de solo lectura y las
dos variables del perfil documental si vas a probarlo. Comprueba su
verificación en el registro de arranque del backend.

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
CHROMA_COLLECTION=rag_playas_gold_a_86418c3fce3d
RAG_VIGENCIA_FECHA_CORTE=2026-12-21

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

### Colecciones con vigencia controlada

En AWS, ejecuta primero `vector-infraestructura/scripts/deploy.sh`. Crea
y verifica la colección nueva junto a la anterior. A continuación ejecuta
`rag/infrastructure/scripts/deploy.sh`. El segundo verifica la colección
declarada y se detiene si falta. La colección anterior queda disponible
para la vuelta.

Antes de cambiar la colección, define `RAG_VIGENCIA_FECHA_CORTE` con
el corte aprobado en formato `AAAA-MM-DD`. A continuación cambia la
colección y configura la ruta y la huella de su propia procedencia.
El arranque exige un corte válido cuando encuentra versiones controladas.
Verifica el conteo en `legal_resolution_snapshot_verified` y la disponibilidad
del servicio con el candidato antes de considerar terminada la activación.

### Vuelta en AWS

1. Revierte en `corpus` el commit de selección `4ee6098`. Si el formato
   del commit posterior interfiere, revierte juntos el commit de formato y
   el de selección en orden inverso. Publica la reversión y confirma que
   `corpus` remoto apunta a esa revisión.
2. Desde esa revisión, ejecuta primero
   `vector-infraestructura/scripts/deploy.sh`. Verifica la colección anterior
   `rag_playas_gold_a_cc7bf44b54a9` con el paquete que selecciona la reversión.
3. Ejecuta `rag/infrastructure/scripts/deploy.sh` y confirma la colección
   activa y la disponibilidad de la revisión anterior.

La revisión de la r5 usa los campos `collection` y
`vigencia_fecha_corte` de su manifiesto para configurar ECS. El
manifiesto histórico de `cc7bf44b` carece de esos campos. Por eso,
la reversión restaura juntos el selector, el restaurador y la
configuración de ECS.

### Vuelta en el lab

El Gold combinado es el punto de vuelta del lab. Restaura su colección y
su procedencia, retira `RAG_VIGENCIA_FECHA_CORTE` y comprueba la paridad
con sus listas archivadas.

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
