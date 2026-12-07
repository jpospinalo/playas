# Requerimientos de ATLAS (RAG): estado actual y propuestos

Dec 4, 2026 · @Camilo

## 1. Contexto y objetivo

ATLAS es un asistente RAG en español que orienta sobre normatividad y jurisprudencia colombiana de playas, zonas costeras y aguas marítimas. Este documento fija los requerimientos que el sistema ya cumple hoy, vistos desde un único actor, `usuario_registrado`, cuya función es consultar el RAG; al final propone requerimientos nuevos o brechas.

**Base revisada.** Rama `corpus` del repositorio `jpospinalo/playas` (rama de integración; va 12 commits por delante de `main`). Cuando un comportamiento existe solo en `corpus` y aún no en `main` (producción), se marca **\[solo corpus\]**.

**Convenciones.**

- **\[V\]** verificado leyendo el código (archivo citado).
- **\[I\]** inferido de documentación, configuración o comportamiento indirecto; no confirmado con una prueba.
- Prioridad: **Alta** (sin esto no hay producto), **Media** (afecta calidad o confianza), **Baja** (comodidad).
- Ningún requerimiento se validó ejecutando el sistema; la verificación es estática.

## 2. Actor: usuario\_registrado

Persona con cuenta activa en ATLAS (rol `user` en la tabla `users`) que formula consultas jurídicas en lenguaje natural y revisa las respuestas con sus fuentes. Puede ser un profesional del derecho, un ciudadano o pescador, un operador turístico o un funcionario (según `rag/docs/PRODUCT.md`). **\[V\]** `api/models.py`, `api/auth.py`.

- **Precondición:** tiene un JWT válido. Sin sesión, la interfaz solo muestra el modal de autenticación y no permite consultar. **\[V\]** `ChatInterface.tsx`, `get_query_user`.
- **Cómo obtiene la cuenta:** el registro público está **deshabilitado por defecto** (`REGISTER_ENABLED=false`); en ese caso la cuenta la crea un administrador desde `/api/admin/users`. **\[V\]** `config.py`, `routes/auth.py`.
- **Fuera del actor:** los roles `admin` y `super-admin` (gestión de usuarios, lectura de feedback y, desde RF-ADM-08, de conversaciones) existen en el código pero no se documentan aquí salvo como dependencia.

Objetivo del actor: obtener una respuesta en español, trazable a fragmentos del corpus, o una abstención explícita cuando no hay evidencia o la pregunta está fuera de alcance.

## 3. Requerimientos funcionales vigentes

Hoy hay 14 requerimientos funcionales implementados para `usuario_registrado`; el núcleo (RF-04 a RF-08) es la consulta con alcance controlado, recuperación híbrida y citas validadas. Rutas de código relativas a `rag/backend/rag/` o `rag/frontend/`.

| ID | Requerimiento | Prioridad | Evidencia |
| --- | --- | --- | --- |
| RF-01 | Iniciar sesión con correo y contraseña | Alta | \[V\] `api/routes/auth.py` |
| RF-02 | Registrarse (si el registro público está habilitado) | Media | \[V\] `api/routes/auth.py`, `config.py` |
| RF-03 | Mantener, revalidar y cerrar la sesión | Alta | \[V\] `api/auth.py`, `lib/auth.ts`, `AuthProvider.tsx` |
| RF-04 | Formular una consulta en lenguaje natural | Alta | \[V\] `api/schemas.py`, `api/main.py` |
| RF-05 | Controlar el alcance: responder, pedir aclaración o abstenerse | Alta | \[V\] `core/agent.py`, `core/domain_scope.py` |
| RF-06 | Recuperar evidencia del corpus (híbrida BM25 + vectorial) | Alta | \[V\] `core/retriever.py`, `core/agent.py` |
| RF-07 | Generar respuesta solo con citas válidas | Alta | \[V\] `core/agent.py` (`_validate_citations`) |
| RF-08 | Consultar las fuentes de cada respuesta | Alta | \[V\] `api/schemas.py`, `SourcesAccordion.tsx` |
| RF-09 | Seguir el progreso por streaming y detener la generación | Media | \[V\] `api/main.py` (`/api/query/stream`), `hooks/useChat.ts` |
| RF-10 | Gestionar conversaciones multiturno propias | Alta | \[V\] `api/routes/conversations.py`, `hooks/useConversations.ts` |
| RF-11 | Reintentar un turno sin duplicar la respuesta | Media | \[V\] `api/assistant_turns.py` (`saved_answer`) |
| RF-12 | Calificar una respuesta concreta | Media | \[V\] `api/routes/feedback.py` |
| RF-13 | Enviar feedback general de la experiencia | Baja | \[V\] `api/routes/feedback.py`, `FeedbackModal.tsx` |
| RF-14 | Ver aviso de límite de contexto y buscar conversaciones | Baja | \[V\] `ContextWarning.tsx`, `ConversationSearchDialog.tsx` |

### Criterios de aceptación

**RF-01 Iniciar sesión**

- Dado un usuario existente, cuando envía correo (sin importar mayúsculas ni espacios) y contraseña correctos a `POST /api/auth/login`, entonces recibe 200 con `access_token` JWT (HS256, vigencia de 1 h renovable hasta 7 días desde el login; ver RF-03), `user_id`, `email`, `display_name`, `user_type` y `role`.
- Dado un correo inexistente o una contraseña errónea, cuando intenta entrar, entonces recibe 401 con el mismo mensaje “Correo o contraseña incorrectos.” en ambos casos (se verifica un hash ficticio para no revelar si el correo existe).
- Dado un hash heredado, cuando el login es exitoso, entonces el hash se actualiza al formato vigente sin bloquear el acceso.

**RF-02 Registrarse**

- Dado `REGISTER_ENABLED=false` (valor por defecto), cuando se llama `POST /api/auth/register`, entonces responde 403 “El registro público está deshabilitado.”
- Dado el registro habilitado, cuando envía correo nuevo y contraseña de 8 a 1024 caracteres, entonces se crea un usuario con rol `user` y recibe 201 con su JWT.
- Dado un correo ya registrado (incluso en carrera concurrente), cuando intenta registrarse, entonces recibe 409.
- La interfaz exige confirmar la contraseña y pide nombres y apellidos. \[V\] `AuthModal.tsx`

**RF-03 Sesión**

- Dado un token almacenado en `localStorage`, cuando la aplicación carga, entonces revalida la sesión con `GET /api/auth/me` y refresca rol y datos desde la base.
- Dado un token expirado, inválido, de un usuario borrado o con `session_version` distinta (p. ej. tras un cambio de contraseña hecho por un admin), cuando hace cualquier petición protegida, entonces recibe 401 y la interfaz vuelve al login con un mensaje de sesión expirada.
- Cuando el usuario cierra sesión, entonces se borran token y datos locales y se descarta el estado del chat. Además, `POST /api/auth/logout` rota `session_version`: ese token y los de las demás sesiones de la cuenta reciben 401 (RP-02). Si el servidor no responde, el cierre local ocurre igual. \[V\] `routes/auth.py`, `AuthProvider.tsx`
- Mientras la sesión está abierta, el frontend renueva el token 5 min antes de que expire con `POST /api/auth/refresh`; las demás pestañas de la misma cuenta adoptan el token nuevo sin recargar. La renovación conserva el momento del login: pasados 7 días (8 h para la cuenta admin) ya no se renueva y hay que volver a iniciar sesión. Un token ya expirado no se renueva, así que tras más de 1 h sin la pestaña activa (p. ej. con el equipo suspendido) hay que iniciar sesión de nuevo. \[V\] `api/auth.py`, `routes/auth.py`, `AuthProvider.tsx`

**RF-04 Formular consulta**

- Dado un usuario autenticado, cuando envía `question` de 1 a 4000 caracteres (se recortan espacios) a `POST /api/query` o `/api/query/stream`, entonces el grafo procesa la consulta.
- Dada una pregunta vacía o de más de 4000 caracteres, entonces recibe 422.
- Puede acotar por `doc_types` ∈ {`jurisprudencia`, `normativa`} sin duplicados; si no lo indica, se consultan ambos. El filtro existe en la API; no se encontró un control para elegirlo en la interfaz. \[V\]
- Parámetros `k` (1–8, por defecto 4) y `k_candidates` (4–20, por defecto 8, ≥ `k`).

**RF-05 Control de alcance**

- Cuando la consulta se clasifica `out_of_scope`, entonces no se recupera evidencia y se responde un texto fijo que delimita el ámbito (playas, zonas costeras, aguas marítimas y bienes de uso público en Colombia), sin fuentes.
- Cuando se clasifica `needs_clarification`, entonces se pide el dato faltante específico: radicado o providencia, fecha de notificación, municipio o playa, actividad, o norma/plan concreto.
- Cuando es un saludo o agradecimiento (`conversation`), entonces responde brevemente sin recuperar.
- Solo `in_scope` pasa a recuperación. La ruta se devuelve en `query_route` y la interfaz la etiqueta para aclaración y fuera de alcance **\[solo corpus\]**.

**RF-06 Recuperación**

- Dada una consulta `in_scope`, entonces se ejecuta una única recuperación híbrida (BM25 + embeddings Ollama en ChromaDB, fusión RRF) sobre la consulta enriquecida, respetando `doc_types`.
- La consulta enriquecida usada se devuelve en `enriched_query`.
- Para preguntas con radicado, la evidencia documental se verifica contra un índice de resolución antes de atribuir órdenes a una instancia; si no se acredita, se responde que no es posible atribuirla. \[V\] `core/legal_resolution.py`

**RF-07 Respuesta con citas válidas**

- Dado que no se recuperó ningún fragmento, entonces responde “evidencia insuficiente” con motivo y cómo reformular.
- Dada una respuesta generada, cuando no contiene al menos una cita `[n]` o alguna apunta fuera de 1..N fragmentos, entonces el texto se reemplaza por “no fue posible producir una respuesta verificable”.
- La validación comprueba el formato y rango de las citas, no que el fragmento respalde semánticamente la afirmación. \[V\]

**RF-08 Fuentes**

- Cada respuesta incluye `sources` agrupadas por documento: archivo, título, tipo, metadatos y fragmentos numerados con su contenido.
- La interfaz muestra las fuentes en un acordeón expandible y distingue fragmentos citados de consultados **\[solo corpus\]**.
- Los enlaces que escriba el modelo se muestran como texto, no como hipervínculos **\[solo corpus\]**.

**RF-09 Streaming y cancelación**

- Cuando usa `/api/query/stream`, entonces recibe eventos SSE `status` (enriching, retrieving, generating), luego la respuesta ya validada en fragmentos `token` de 120 caracteres, luego `sources` y `[DONE]`.
- Ante un fallo o tiempo agotado, recibe un evento `error` con mensaje genérico en español, sin detalles internos.
- El texto no se transmite token a token desde el LLM: se emite después de validar las citas. \[V\]
- Cuando pulsa “Detener”, entonces la petición se aborta y el turno no se guarda como respondido.

**RF-10 Conversaciones**

- Puede crear, listar (más reciente primero), abrir, renombrar (1–120 caracteres) y eliminar sus conversaciones; al eliminar se borran mensajes y memoria del grafo.
- El título se genera con IA a partir del primer mensaje.
- Dada una conversación de otro usuario, cuando intenta leerla, escribirla o borrarla, entonces recibe 404.
- Dada una conversación existente tras un reinicio del servidor, cuando continúa preguntando, entonces el historial se rehidrata desde SQL y el agente conserva el contexto multiturno.
- Dos turnos simultáneos en la misma conversación se serializan.

**RF-11 Reintento idempotente**

- Dado un `current_message_id` ya respondido y guardado, cuando el cliente reenvía el turno, entonces recibe la respuesta guardada sin volver a invocar el LLM.

**RF-12 Calificar respuesta**

- Dado un mensaje de asistente en una conversación propia, cuando envía pertinencia y precisión (1–5) y opcionalmente la respuesta esperada, entonces se guarda una calificación por usuario y mensaje; la calificación se conserva al recargar el historial **\[solo corpus\]**.
- Dado un mensaje ajeno o de rol usuario, entonces recibe 404.

**RF-13 Feedback general**

- Puede calificar tono, longitud, usabilidad y valoración general (1–5) con comentario opcional, asociado o no a una conversación propia.

**RF-14 Aviso de contexto y búsqueda**

- Cuando el contexto de la conversación supera el 60 % de `context_limit` (200 000 tokens por defecto), entonces se muestra un aviso suave; por encima del 80 %, uno prominente que recomienda iniciar otra conversación.
- Puede buscar entre sus conversaciones por texto desde un diálogo de búsqueda. \[I\] el filtrado parece hacerse en el cliente sobre títulos.

## 4. Requerimientos no funcionales vigentes

Los controles de protección existen, pero varios vienen **apagados por defecto** (modo `off`) y no hay metas numéricas de latencia ni disponibilidad. Los valores son los por defecto de `config.py`; el despliegue puede cambiarlos por variables de entorno.

| ID | Categoría | Requerimiento vigente | Evidencia |
| --- | --- | --- | --- |
| RNF-01 | Seguridad | Toda consulta, conversación y feedback exige JWT válido; la identidad y el rol se releen de la base en cada petición. | \[V\] `api/auth.py` |
| RNF-02 | Seguridad | El backend no arranca sin `JWT_SECRET_KEY` propio (rechaza vacío o el valor de ejemplo). | \[V\] `api/auth.py` |
| RNF-03 | Seguridad | Contraseñas con hash bcrypt (prefijo `v2`), rehash oportunista y máximo 2 cálculos de hash simultáneos. | \[V\] `api/passwords.py`, `config.py` |
| RNF-04 | Seguridad | Cada usuario solo accede a sus conversaciones, mensajes y calificaciones (404 si no es dueño). | \[V\] `routes/conversations.py`, `routes/feedback.py` |
| RNF-05 | Seguridad | Límites de frecuencia configurables (`off`/`observe`/`enforce`): consultas 10 por 60 s por usuario, títulos 5 por 60 s, login 10 por 300 s por correo+IP. Todos en `off` por defecto. | \[V\] `config.py`, `api/rate_limit.py` |
| RNF-06 | Seguridad | Los errores al usuario son genéricos; los logs registran tipo de error y métricas, nunca pregunta, respuesta ni identificadores internos. | \[V\] `api/main.py`, `core/observability.py` |
| RNF-07 | Seguridad | La app no puede incrustarse en iframes y envía CSP en modo reporte **\[solo corpus\]**. Secretos de ECS vía Secrets Manager **\[solo corpus\]**. | \[V\] `next.config.ts`, `scripts/ecs_secret_refs.py` |
| RNF-08 | Seguridad | El despliegue se sirve por HTTP (sin TLS) por decisión vigente; el token vive en `localStorage`. | \[V\] `CLAUDE.md`, `lib/auth.ts` |
| RNF-09 | Rendimiento | Tiempo máximo por consulta 280 s (`/api/query`); 285 s por etapa en streaming; 30 s por búsqueda en Chroma. Al vencer: 504 o evento `error`. | \[V\] `config.py`, `api/main.py` |
| RNF-10 | Rendimiento | Contrapresión global de 20 consultas simultáneas que responde 503 con `Retry-After: 1`; en `off` por defecto. | \[V\] `api/rate_limit.py` |
| RNF-11 | Disponibilidad | `/api/health` (proceso vivo) y `/api/ready` (grafo compilado, índice BM25 no vacío, base de datos en 2 s). `/api/ready` no vuelve a comprobar Chroma ni Ollama después del arranque. | \[V\] `api/main.py` |
| RNF-12 | Disponibilidad | La memoria del agente vive en el proceso (MemorySaver); tras un reinicio se rehidrata desde SQL. Esto supone una sola réplica del backend. | \[V\] `api/main.py`; \[I\] réplica única |
| RNF-13 | Disponibilidad | Infraestructura en AWS (ALB, ECS Fargate, Postgres en EFS, EC2 para ChromaDB y Ollama) que se enciende y apaga con `start.sh`/`stop.sh`; fuera de esos periodos el servicio no está disponible. | \[V\] `rag/infrastructure/README.md` |
| RNF-14 | Portabilidad | El LLM se elige por la clave presente, en orden OpenAI, OpenRouter, Gemini. Embeddings con Ollama. | \[V\] `core/llm_factory.py` |
| RNF-15 | Observabilidad | Logs por etapa (enriquecimiento, recuperación, generación) con duración, tokens por llamada al LLM, errores de formato de cita, alerta de contexto > 80 000 caracteres y conteo de consultas activas. No hay métricas exportadas ni trazas distribuidas. | \[V\] `core/observability.py`, `core/llm_factory.py` |
| RNF-16 | Usabilidad | Interfaz en español, tema claro/oscuro/sistema, respeto de `prefers-reduced-motion`, navegación por teclado y foco visible; sin conformidad WCAG declarada. | \[I\] `rag/docs/PRODUCT.md` |
| RNF-17 | Mantenibilidad | Python 3.12 con locks fijos, pruebas unitarias sin servicios externos (102 archivos en `rag/tests/unit`) y CI con 5 jobs en `main`. | \[V\] repo; CI verde en `main` el 2026-12-04 |

## 5. Propuestos (no implementados)

> Esta sección **no describe el sistema actual**. Son requerimientos nuevos o brechas detectadas en la revisión, para discutir y priorizar.

Las brechas más urgentes son de seguridad de la cuenta: el usuario no puede cambiar ni recuperar su contraseña, y los límites de abuso están apagados por defecto.

### 5.1 Cuenta y seguridad

| ID | Propuesta | Justificación | Prioridad | Criterio de aceptación (borrador) |
| --- | --- | --- | --- | --- |
| RP-01 | Cambio de contraseña propio y recuperación por correo | Hoy solo un admin puede cambiarla (`PATCH /api/admin/users/{uid}/password`); con registro deshabilitado, el usuario depende del admin para todo. | Alta | Dado un usuario autenticado, cuando cambia su contraseña con la actual, entonces las demás sesiones quedan invalidadas. |
| RP-02 | Cierre de sesión que revoque el token en el servidor y vigencia más corta (con renovación) | **Implementado** (ver RF-03): el logout rota `session_version` y cierra todas las sesiones de la cuenta, porque el token no lleva identificador propio; el token dura 1 h (`JWT_EXPIRE_MINUTES`) y se renueva hasta 7 días desde el login (`JWT_SESSION_MAX_MINUTES`). | Alta | Dado un logout, cuando se reutiliza ese token, entonces recibe 401. |
| RP-03 | Activar en producción los límites de consulta, login y contrapresión (`enforce`) | Están en `off` por defecto; cada consulta tiene costo de LLM. El límite de login requiere antes una política de `X-Forwarded-For` porque hay un ALB delante. | Alta | Dado un usuario que supera 10 consultas en 60 s, entonces recibe 429 y un mensaje claro en la interfaz. |
| RP-04 | Servir la aplicación por HTTPS | Token y contraseñas viajan sin cifrar; contradice la decisión vigente de usar HTTP, por eso queda como pregunta abierta. | Alta | Todo acceso HTTP redirige a HTTPS. |
| RP-05 | Eliminar mi cuenta y descargar mis datos; política de retención | Se guardan correo, nombre, preguntas y feedback; la Ley 1581 de 2012 (hábeas data) da derecho a consulta y supresión. \[I\] aplicabilidad a confirmar con asesoría. | Media | Dado un usuario que solicita borrar su cuenta, entonces se eliminan sus conversaciones, mensajes y feedback. |

### 5.2 Consulta y respuesta

| ID | Propuesta | Justificación | Prioridad | Criterio de aceptación (borrador) |
| --- | --- | --- | --- | --- |
| RP-06 | Selector de tipo de documento (normativa / jurisprudencia) en la interfaz | La API ya acepta `doc_types` pero el usuario no puede usarlo. | Media | Dado el filtro “normativa”, entonces todas las fuentes devueltas son de ese tipo. |
| RP-07 | Verificar que la cita respalda la afirmación, no solo su formato | Hoy `[n]` solo se valida por rango. Ya existe un observador de literales de cita (`CITATION_LITERAL_OBSERVE`, en modo observación) que podría medir y luego aplicarse. | Media | Dada una afirmación citada sin soporte en el fragmento, entonces se marca o se omite. |
| RP-08 | Enlace al documento original de cada fuente (PDF del corpus o fuente oficial) | El producto promete contrastar la fuente primaria; hoy solo se ven fragmentos y metadatos. | Media | Cada fuente muestra un enlace que abre el documento completo. |
| RP-09 | Fecha de corte del corpus y advertencia de vigencia | Una norma derogada o modificada puede citarse como vigente; el usuario no sabe hasta qué fecha está actualizado el corpus. | Media | La interfaz muestra la fecha de la última actualización del corpus. |
| RP-10 | Aviso legal visible junto a las respuestas | `PRODUCT.md` dice que ATLAS no reemplaza a un abogado; no se verificó que la interfaz lo muestre en el chat. \[I\] | Media | Cada respuesta jurídica muestra o enlaza el aviso. |
| RP-11 | Copiar o exportar una respuesta con sus citas (Markdown o PDF) | Uso profesional en escritos y conceptos; no se encontró botón de copiar ni exportar. | Baja | Dada una respuesta, cuando pulsa copiar, entonces el portapapeles contiene texto y referencias. |

### 5.3 Calidad de servicio y operación

| ID | Propuesta | Justificación | Prioridad | Criterio de aceptación (borrador) |
| --- | --- | --- | --- | --- |
| RP-12 | Metas de latencia (p. ej. p95 de respuesta) y de disponibilidad en horario de servicio | Solo hay techos de 280 s; sin meta no se puede saber si el servicio cumple. | Media | Se publica el p95 semanal y se compara con la meta acordada. |
| RP-13 | Readiness que compruebe Chroma, Ollama y el proveedor LLM en vivo | `/api/ready` puede decir “ready” con Chroma u Ollama caídos tras el arranque. | Media | Con Chroma caído, `/api/ready` responde 503 en menos de 5 s. |
| RP-14 | Memoria de conversación persistente (checkpointer en Postgres) | MemorySaver ata el backend a una réplica; escalar horizontalmente rompe el multiturno. | Media | Con 2 réplicas, un turno atendido por otra réplica conserva el contexto. |
| RP-15 | Mensaje claro cuando el servicio está apagado (fuera de `start.sh`) | El usuario ve un error genérico o nada. | Baja | Con el backend detenido, la interfaz indica que el servicio no está disponible. |
| RP-16 | Métricas y alertas exportadas (errores, latencia, abstenciones, citas inválidas) | Hoy solo hay logs; la tasa de abstención y de citas inválidas es señal directa de calidad. | Media | Un tablero muestra esas tasas por día y alerta si superan el umbral. |
| RP-17 | Paginación de conversaciones y mensajes | Las listas no tienen límite; crecen con el uso. | Baja | La lista devuelve páginas de tamaño fijo con cursor. |

## 6. Fuera de alcance

- Funciones de administrador (`/api/admin/*`): la lectura de feedback y, desde RF-ADM-08, de conversaciones. La gestión de cuentas ya se especifica en la sección 8.
- Ingesta del corpus (`ingesta/`), indexación en ChromaDB e infraestructura de vectores.
- Evaluación offline del RAG (`rag/evaluation/`).
- Usuarios anónimos: hoy no pueden consultar y este documento no propone habilitarlos.
- Asesoría jurídica vinculante: ATLAS orienta; no sustituye a un abogado.

## 7. Preguntas abiertas

- [ ] ¿El registro público debe seguir deshabilitado (cuentas creadas por admin) o se abrirá? Cambia la prioridad de RP-01 y RP-03.
- [ ] ¿Se mantiene HTTP sin TLS en producción, o RP-04 entra al plan? Es la brecha de mayor riesgo para credenciales.
- [ ] ¿Qué valores de `RAG_RATE_LIMIT_MODE`, `AUTH_RATE_LIMIT_MODE` y `RAG_BACKPRESSURE_MODE` están configurados hoy en ECS? El código solo muestra los valores por defecto (`off`).
- [ ] ¿Cuándo se integra `corpus` en `main`? Lo marcado \[solo corpus\] no está en producción.
- [ ] ¿Qué latencia y horario de servicio son aceptables para los usuarios (RP-12)?
- [ ] ¿Cuánto tiempo deben conservarse preguntas, respuestas y feedback (RP-05)?
- [ ] ¿Se necesita distinguir tipos de usuario (campo `user_type` ya existe) con permisos o límites distintos, o `usuario_registrado` sigue siendo un actor único?

## 8. Actor: administrador

El administrador es la persona dueña de la única cuenta con rol `admin`, y gestiona las cuentas de usuario de ATLAS: las crea, las desactiva o reactiva, restablece contraseñas y busca usuarios. Gran parte de esto ya existe: hay un panel `/admin` con listado, alta y cambio de contraseña; faltan desactivar, búsqueda y auditoría. **\[V\]** `api/routes/admin.py`, `api/auth.py`, `frontend/app/admin/`. El código de administración es igual en `main` y `corpus`, así que nada de esta sección es \[solo corpus\].

**Decisión tomada.** El administrador es un rol dentro de la misma aplicación (mismo login, pantallas extra en el frontend, endpoints protegidos por rol), no una consola aparte. Las implicaciones están en 8.4.

**Una sola cuenta de administrador (decidido el 4 de diciembre de 2026).** Por ahora existe una única cuenta con rol `admin`, sin `super-admin`. Se crea y se mantiene solo con un comando de consola (RNF-ADM-05); el panel no crea admins ni asigna roles. El código actual sí distingue `super-admin` \[V\]; ese valor se retira. Tener varios admins queda como pregunta futura en 8.5.

**Alcance.** Gestión de cuentas y, desde esta revisión, lectura de las conversaciones de cualquier usuario (RF-ADM-08): no solo las que tienen feedback, sino todas, en modo solo lectura. Las pantallas "Conversaciones" y "Mensajes" del panel, que hasta ahora solo listaban lo calificado, muestran también lo no calificado y permiten filtrar por usuario (RF-ADM-09). Quedan fuera la gestión del corpus, la calidad de respuestas, las métricas y la configuración.

| Aspecto | Estado hoy | Evidencia |
| --- | --- | --- |
| Roles | Columna `users.role` de texto, por defecto `user`. Valores con efecto: `admin` y `super-admin`. No hay tabla de roles ni lista cerrada. | \[V\] `api/models.py` |
| Autorización | `require_admin` exige `admin` o `super-admin` y lee el rol desde SQL en cada petición, no desde el token. Un cambio de rol surte efecto en la siguiente petición. | \[V\] `api/auth.py` |
| Invalidación de sesiones | `users.session_version`: si cambia, todo token emitido antes recibe 401. Hoy solo lo rota el cambio de contraseña hecho por un admin. | \[V\] `api/auth.py`, `routes/admin.py` |
| Vigencia del token | 1 h (`JWT_EXPIRE_MINUTES=60`), renovable con `POST /api/auth/refresh` hasta un tope desde el login: 7 días para usuarios (`JWT_SESSION_MAX_MINUTES`) y 8 h para la cuenta admin (`JWT_ADMIN_EXPIRE_MINUTES`). | \[V\] `config.py`, `api/auth.py` |
| Listar usuarios | `GET /api/admin/users` devuelve todos, sin paginación, búsqueda ni filtros. | \[V\] `routes/admin.py` |
| Crear cuenta | `POST /api/admin/users`: siempre con rol `user`, 409 si el correo existe, contraseña de 8 a 1024 caracteres, sin correo de bienvenida. | \[V\] `routes/admin.py`, `schemas.py` |
| Restablecer contraseña | `PATCH /api/admin/users/{uid}/password`: invalida las sesiones del usuario. Un `admin` no puede cambiar la de un `super-admin`, pero sí la de otro `admin`. | \[V\] `routes/admin.py` |
| Desactivar o reactivar | No existe; no hay columna de estado y el login no comprueba ninguna. | \[V\] `api/models.py`, `routes/auth.py` |
| Asignar rol | No existe endpoint. La pantalla dice "Los roles se asignan manualmente desde la consola de administración", lo que sugiere un `UPDATE` directo en la base. | \[V\] texto en `usuarios/page.tsx`; \[I\] el método real |
| Primer admin | No hay script, comando ni semilla en el repositorio. | \[V\] búsqueda en el repo; \[I\] se hizo a mano en SQL |
| Auditoría | Ninguna acción de admin se registra (ni tabla ni log). | \[V\] `routes/admin.py` |
| Correo saliente | No hay SMTP ni SES configurado. | \[V\] búsqueda en `rag/` |
| Ver conversaciones de un usuario | No existe un listado general: el panel solo lee feedback (mensajes o conversaciones calificados), no las conversaciones completas de alguien sin calificar nada. | \[V\] `routes/admin.py` (solo feedback), `routes/conversations.py` (sin ruta para que un admin vea las de otro usuario) |
| Pantallas "Conversaciones" y "Mensajes" | Listan solo filas de `Feedback`/`MessageFeedback`: una conversación o un mensaje sin calificación nunca aparece ahí, ni hay forma de filtrar por usuario; solo se ve por filtro de fecha o de calificación. | \[V\] `routes/admin.py` (`list_feedback`, `list_message_feedback`), `frontend/app/admin/feedback/`, `frontend/app/admin/message-feedback/` |

### 8.1 Requerimientos funcionales

Ocho requerimientos activos y uno diferido cubren la gestión de cuentas y, desde esta revisión, la lectura de conversaciones: tres ya existen, uno existe a medias, cuatro son nuevos y RF-ADM-06 se difiere mientras haya una sola cuenta admin. Estado: **Existe** (se documenta tal cual o con un ajuste menor), **Parcial** (existe y se amplía), **Nuevo**, **Diferido**.

| ID | Requerimiento | Estado | Prioridad | Relación |
| --- | --- | --- | --- | --- |
| RF-ADM-01 | Acceder al panel de administración solo con rol `admin`; el resto ve 403 en la interfaz y recibe 403 en la API. | Existe \[V\] | Alta | RF-01, RF-03 |
| RF-ADM-02 | Listar usuarios con paginación en el servidor, búsqueda por correo o nombre, filtros por rol y estado, y columnas correo, nombre, rol, estado y fecha de alta. | Parcial \[V\] (hoy lista todo, sin búsqueda) | Alta | — |
| RF-ADM-03 | Crear una cuenta con correo, nombre opcional y contraseña inicial, siempre con rol `user`. | Existe \[V\] | Alta | RF-02, RP-01 |
| RF-ADM-04 | Restablecer la contraseña de una cuenta `user`; invalida todas sus sesiones. | Existe \[V\]; se excluye la cuenta admin (RNF-ADM-03) | Alta | RP-01, RP-02 |
| RF-ADM-05 | Desactivar y reactivar una cuenta `user` sin borrar sus datos. Una cuenta desactivada no puede iniciar sesión y sus tokens vigentes dejan de servir de inmediato. | Nuevo \[V\] (no hay campo de estado) | Alta | RP-02, RP-05 |
| RF-ADM-06 | Asignar o quitar el rol `admin` desde el panel. | Diferido: no aplica con una sola cuenta admin (ver 8.5) | — | — |
| RF-ADM-07 | Cerrar todas las sesiones de una cuenta `user` sin cambiar su contraseña, por ejemplo ante un equipo perdido. | Nuevo | Media | RP-02 |
| RF-ADM-08 | Ver todas las conversaciones de cualquier usuario, con sus mensajes, no solo las que tienen feedback; listarlas paginadas y filtrarlas por usuario. Solo lectura: no permite editar, calificar ni eliminar. | Nuevo | Media | RF-10, RP-05 |
| RF-ADM-09 | En las pantallas "Conversaciones" y "Mensajes", ver todas las conversaciones y todos los mensajes de asistente, calificados o no, no solo las filas con feedback; filtrar por email de usuario. "Resumen" muestra además cuántas tienen calificación sobre el total. | Nuevo | Media | RF-ADM-08 |

Desactivar es distinto de eliminar: la eliminación de cuentas y datos sigue en RP-05 y queda fuera de este alcance. RF-ADM-05 y RF-ADM-07 reutilizan `session_version`, el mismo mecanismo que necesita RP-02 para el logout. RF-ADM-08 es el único de los ocho que da acceso a contenido de otra persona (no solo a metadatos de su cuenta); por eso su auditoría se trata distinto en RNF-ADM-04. RF-ADM-09 solo amplía qué metadatos y calificaciones se listan (como RF-ADM-02), no da acceso a mensajes de una conversación ajena — eso sigue siendo exclusivo de RF-ADM-08 y de su auditoría.

### 8.2 Criterios de aceptación

**RF-ADM-01 Acceso al panel**

- Dado un usuario con rol `user`, cuando abre `/admin`, entonces ve "Acceso restringido" y cualquier llamada a `/api/admin/*` con su token devuelve 403. \[V\] hoy.
- Dado un admin al que se le quita el rol, cuando hace su siguiente petición a `/api/admin/*`, entonces recibe 403 aunque su token siga vigente. \[V\] hoy, porque el rol se lee de SQL.

**RF-ADM-02 Listar y buscar**

- Dado un admin, cuando escribe parte de un correo o nombre, entonces ve solo las cuentas que coinciden, sin distinguir mayúsculas ni tildes.
- Dado más de una página de resultados, cuando cambia de página, entonces el servidor devuelve como máximo 100 filas en orden estable (fecha de alta descendente y desempate por id, como ya hace el listado de feedback).
- Dado un filtro "Desactivadas", entonces solo aparecen cuentas desactivadas.

**RF-ADM-03 Crear cuenta**

- Dado un correo nuevo, cuando el admin crea la cuenta, entonces se guarda en minúsculas con rol `user` y el usuario puede iniciar sesión. \[V\] hoy.
- Dado un correo ya registrado, entonces recibe 409 y no se crea nada. \[V\] hoy.
- Dado cualquier intento de crear desde el panel una cuenta con rol distinto de `user`, entonces recibe 422 y no se crea nada.

**RF-ADM-04 Restablecer contraseña**

- Dado un admin, cuando restablece la contraseña de un usuario, entonces los tokens anteriores de ese usuario reciben 401 y la nueva contraseña funciona. \[V\] hoy.
- Dado el admin, cuando intenta cambiar desde el panel la contraseña de la cuenta `admin` (la suya), entonces recibe 403; eso se hace con el comando de consola (RNF-ADM-05) o, cuando exista, con RP-01.
- Dado que RP-01 se implemente, cuando el admin restablece una contraseña, entonces el usuario debe cambiarla en su siguiente inicio de sesión.

**RF-ADM-05 Desactivar y reactivar**

- Dada una cuenta activa, cuando el admin la desactiva, entonces su siguiente petición con un token vigente recibe 401 y el login responde con el mismo mensaje genérico que una contraseña incorrecta.
- Dada una cuenta desactivada, cuando el admin la reactiva, entonces puede iniciar sesión con su contraseña de siempre y conserva sus conversaciones; los tokens anteriores a la desactivación siguen sin servir.
- Dado el admin, cuando intenta desactivar su propia cuenta, entonces recibe 409 y la cuenta sigue activa (RNF-ADM-02).
- Antes de desactivar, la interfaz pide confirmación mostrando el correo de la cuenta.

**RF-ADM-06 Asignar rol**

- Diferido mientras exista una sola cuenta admin (ver 8.5).

**RF-ADM-07 Cerrar sesiones**

- Dado un usuario con sesiones abiertas en dos equipos, cuando el admin cierra sus sesiones, entonces ambos tokens reciben 401 y la contraseña no cambia.

**RF-ADM-08 Ver conversaciones**

- Dado un admin que abre el detalle de un usuario, entonces ve todas sus conversaciones ordenadas por fecha más reciente, tengan o no feedback, paginadas igual que RF-ADM-02.
- Dado que abre una conversación, entonces ve sus mensajes (pregunta y respuesta) en el mismo orden en que los ve el propio usuario, en modo solo lectura: no hay botón para editarla, calificarla ni eliminarla desde el panel.
- Dado un usuario sin ninguna calificación, entonces sus conversaciones aparecen igual que las de cualquier otro; RF-ADM-08 no depende de que exista feedback.
- Dado que el admin abre una conversación ajena, entonces la acción queda en la auditoría (RNF-ADM-04) con el id de la conversación y de su dueño, aunque sea una lectura.

**RF-ADM-09 Ver todas, calificadas o no**

- Dado un admin en "Conversaciones", cuando hay conversaciones con y sin feedback, entonces ambas aparecen en la misma tabla; las sin feedback muestran "Sin calificar" en vez de estrellas.
- Dado un feedback general enviado sin conversación activa (la calificación lo permite), entonces también aparece en "Conversaciones", junto con las que sí pertenecen a una conversación.
- Dado un admin en "Mensajes", cuando hay mensajes de asistente con y sin feedback, entonces ambos aparecen; los mensajes del propio usuario nunca aparecen, porque no se pueden calificar.
- Dado el filtro por usuario, cuando el admin escribe parte de un correo, entonces solo ve conversaciones o mensajes de cuentas cuyo correo coincide, sin distinguir mayúsculas ni tildes (mismo criterio que RF-ADM-02).
- Dado un filtro de calificación mínima o máxima, entonces solo se aplica a las filas que sí tienen calificación; una fila sin calificación nunca cuenta como si su calificación fuera 0.
- Dado "Resumen", entonces muestra, junto al promedio de calificaciones, cuántas conversaciones (o mensajes) tienen calificación sobre el total que existe.
- Listar aquí no se audita (como RF-ADM-02): solo expone metadatos y calificaciones ya visibles para quien tiene el rol `admin`, no el contenido de los mensajes de una conversación ajena — eso sigue exigiendo RF-ADM-08.

### 8.3 Requerimientos no funcionales

| ID | Requerimiento | Por qué | Prioridad |
| --- | --- | --- | --- |
| RNF-ADM-01 Autorización en el servidor | Todo endpoint de `/api/admin/*` usa `require_admin`. Ocultar botones en el frontend no cuenta como control. | Con la app compartida, los endpoints admin son alcanzables desde internet; el rol en SQL es la única barrera. \[V\] hoy se cumple. | Alta |
| RNF-ADM-02 Cuenta admin protegida | Desde el panel no se puede desactivar ni degradar la cuenta admin, ni cerrar sus sesiones, aunque lo intente ella misma; la API responde 409. Cuando el comando de consola la sustituye, crea o promueve la nueva y degrada la anterior en una sola transacción, para que nunca haya cero ni dos admins activos. | Sin admin activo, recuperar el sistema exige entrar a la base de datos. | Alta |
| RNF-ADM-03 Una sola cuenta admin | Existe como máximo una cuenta con rol `admin`, y el panel solo actúa sobre cuentas `user`. Crear, sustituir o cambiar la contraseña de la cuenta admin se hace solo con el comando de RNF-ADM-05. `super-admin` se retira. | Elimina el riesgo de que un admin tome la cuenta de otro, hoy posible \[V\] `routes/admin.py`. A cambio, si esa persona no está disponible, solo un operador con acceso a la base recupera el acceso. | Alta |
| RNF-ADM-04 Auditoría | Cada acción admin (crear, desactivar, reactivar, restablecer contraseña, cambiar rol, cerrar sesiones) y cada lectura de una conversación ajena (RF-ADM-08) se guarda en una tabla de solo inserción: quién, a quién (o de quién es la conversación), qué acción, valor anterior y nuevo, fecha UTC e IP. Nunca contraseñas, hashes ni el contenido de la conversación. Un intento rechazado por permisos también se registra. | Hoy no queda rastro de ninguna acción. \[V\]. Leer una conversación ajena es distinto de listar cuentas: expone contenido de otra persona, no solo sus metadatos. | Alta |
| RNF-ADM-05 Creación del primer admin | Un comando de consola (por ejemplo `make create-admin` en `rag/`) que el operador ejecuta con acceso a la base. Crea la cuenta admin, restablece su contraseña o la sustituye por la de otra persona (la anterior pasa a `user`). Pide la contraseña por entrada estándar (no como argumento) y nunca deja dos admins activos. No hay endpoint HTTP ni semilla automática por variable de entorno. | Hoy no hay mecanismo en el repo \[V\]; un endpoint de arranque abierto sería la vía de ataque más fácil. | Alta |
| RNF-ADM-06 Sesiones de admin | La sesión de admin tiene un tope más corto que la de usuario (8 h frente a 7 días desde el login, aunque el token se renueve), y desactivar o cambiar rol rota `session_version`. | Un token admin robado viaja por HTTP (RP-04); hoy sirve como máximo 1 h si no se renueva y nunca más allá de 8 h desde el login. \[V\] | Media |
| RNF-ADM-07 Contraseñas | Mismo hashing de `api/passwords.py` y misma política mínima (8 caracteres) que el resto. El panel nunca muestra ni registra la contraseña después de enviarla. | Coherencia con RF-01 y RF-02. \[V\] hoy usa el mismo servicio. | Alta |
| RNF-ADM-08 Migración de esquema | La columna de estado y la tabla de auditoría llegan con una migración explícita, como se hizo con `session_version`; `create_all()` no altera tablas existentes. Las cuentas actuales quedan activas. | \[V\] `api/database.py`, `docs/ARCHITECTURE.md`. | Alta |
| RNF-ADM-09 Rendimiento del listado | Búsqueda, filtros y paginación en SQL, no en el navegador; respuesta bajo 1 s con 10 000 cuentas. | Hoy el listado carga toda la tabla. \[V\]. El umbral es \[I\], a confirmar. | Media |

La mayor dependencia externa es RP-04 (HTTPS): mientras el tráfico vaya por HTTP, las contraseñas que el admin asigna y su propio token viajan sin cifrar.

### 8.4 Misma aplicación frente a consola aparte

La misma aplicación es la opción adecuada para ATLAS: ya está construida en buena parte y cuesta poco, a cambio de que el panel quede expuesto a internet junto con la app. Ese riesgo se reduce con HTTPS, tokens cortos para admins y, si se quiere, un filtro de IP en el balanceador, sin necesidad de una consola aparte.

| Aspecto | Misma aplicación (decidido) | Consola aparte |
| --- | --- | --- |
| Qué existe hoy | Panel `/admin`, endpoints `/api/admin/*` y `require_admin` ya en producción. \[V\] | Nada; habría que construirla desde cero. |
| Esfuerzo | Agregar 4 requerimientos nuevos, ampliar 1 y escribir el comando de consola. | Nueva app, nueva autenticación o integración con la existente, nuevas pruebas. |
| Infraestructura y costo | Ninguna pieza nueva en AWS. | Otro servicio en ECS (o ejecución desde el bastión), su Terraform y su despliegue. |
| Superficie de ataque | Los endpoints admin quedan en el mismo ALB público que la app; los protege solo el JWT y el rol. | Puede quedar en red privada, accesible solo por VPN o bastión (ya existe `ADMIN_SSH_CIDR` \[V\]). |
| Robo de credenciales | Un token o contraseña de admin robado da acceso total desde cualquier lugar, y hoy viaja por HTTP. | El atacante necesita además acceso a la red privada. |
| Inicio de sesión | Mismo login y mismas cuentas; un admin es un usuario con más permisos. | Cuentas y sesiones aparte o compartidas; si se comparten, se pierde parte del aislamiento. |
| Errores de autorización | Un endpoint admin sin `require_admin` quedaría expuesto; se mitiga con pruebas por endpoint (ya existen `test_admin_password_authorization.py` y `test_feedback_authorization.py` \[V\]). | Un fallo así queda contenido en la red privada. |
| Mantenimiento | Un solo despliegue, una sola base de código. | Dos despliegues que deben mantenerse compatibles con el mismo esquema SQL. |
| Experiencia del admin | Usa ATLAS y administra desde el mismo navegador. | Debe conectarse a otra herramienta, quizá con VPN. |

Mitigaciones que convierten el riesgo de la opción decidida en aceptable, de mayor a menor impacto:

1. HTTPS (RP-04). Sin esto, cualquier otra medida es débil.
2. Tokens de admin cortos y rotación de sesiones (RNF-ADM-06).
3. Límite de intentos de login en `enforce` (RP-03).
4. Opcional: permitir `/api/admin/*` solo desde IPs conocidas con una regla del ALB. Da parte del aislamiento de la consola aparte sin construirla.
5. Auditoría (RNF-ADM-04) para detectar abusos después del hecho.

### 8.5 Preguntas abiertas del administrador

- [x] ¿Dos niveles o uno? Decidido: un solo rol `admin`, sin `super-admin`.
- [x] ¿Una sola cuenta admin? Decidido: por ahora una sola, creada y mantenida por consola.
- [ ] ¿Quién podrá ejecutar el comando de consola para recuperar la cuenta admin si su dueño no está disponible? Con una sola cuenta, es la única vía de recuperación.
- [ ] A futuro, ¿harán falta varios admins? Entonces vuelve RF-ADM-06 (asignar el rol desde el panel), RNF-ADM-02 pasa a impedir que queden cero admins activos y RNF-ADM-03 a impedir que un admin cambie la contraseña de otro.
- [ ] ¿Cómo se creó el admin que existe hoy en producción, y con qué rol? Si alguna cuenta tiene `super-admin`, hay que pasarla a `admin` al retirar ese rol.
- [ ] ¿Se necesita eliminar cuentas además de desactivarlas? Depende de RP-05 y de la Ley 1581 de 2012.
- [ ] RF-ADM-08: ¿el admin necesita un motivo documentado (ticket de soporte, solicitud del propio usuario) para abrir una conversación ajena, o basta con tener el rol? Es contenido privado de otra persona, no solo metadatos de su cuenta; afecta la Ley 1581 de 2012 y la confianza de quien usa ATLAS.
- [ ] RF-ADM-08: ¿se avisa al usuario (en la interfaz o por correo, si llega a existir) cuando un admin abre una de sus conversaciones, o la auditoría (RNF-ADM-04) queda solo para revisión interna?
- [ ] RF-ADM-09: el comentario de texto libre de una calificación de conversación es contenido escrito por el usuario, no solo una métrica — ¿debería tratarse con el mismo cuidado que RF-ADM-08 (auditoría), o basta con el control de acceso de rol que ya tiene toda `/api/admin/*`?
- [ ] ¿La contraseña inicial y la restablecida la define el admin y la comunica por fuera (como hoy), o se exige cambiarla al primer inicio? Lo segundo depende de RP-01.
- [ ] ¿Se enviarán correos (bienvenida, aviso de restablecimiento)? Hoy no hay servicio de correo.
- [ ] ¿Quién puede consultar la auditoría, desde dónde (pantalla o solo SQL) y cuánto tiempo se conserva?
- [ ] ¿Se restringe `/api/admin/*` por IP en el ALB? ¿Desde qué redes administran?
- [ ] ¿Cuántas cuentas se esperan en un año? Fija el umbral de RNF-ADM-09.
