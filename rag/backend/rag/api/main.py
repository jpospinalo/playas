"""FastAPI application para el sistema RAG de jurisprudencia de playas.

Expone estos endpoints sobre el agente LangGraph:
  GET  /api/health          — liveness check
  GET  /api/ready            — readiness check (ver docstring de `ready()`)
  POST /api/query           — respuesta completa (JSON)
  POST /api/query/stream    — SSE con etapas y fragmentos de la respuesta ya validada

Run with:
    uv run uvicorn rag.api.main:app --reload --port 8080
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from collections.abc import AsyncGenerator
from contextlib import AsyncExitStack, asynccontextmanager
from typing import Any

from anyio import CancelScope
from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from starlette.types import Receive, Scope, Send

from rag.api.alb_proxy import AlbClientAddressMiddleware, alb_proxy_networks
from rag.api.assistant_turns import persist_answer, saved_answer
from rag.api.conversation_lock import ConversationLockRegistry
from rag.api.query_support import (
    _build_graph_input,
    _clean_answer,
    _docs_to_source_groups,
    _estimate_context_tokens,
    _get_initial_messages,
    _make_config,
)
from rag.api.rate_limit import backpressure, get_query_user
from rag.api.routes.admin import router as admin_router
from rag.api.routes.auth import router as auth_router
from rag.api.routes.conversations import router as conversations_router
from rag.api.routes.feedback import router as feedback_router
from rag.api.schemas import QueryRequest, QueryResponse
from rag.config import (
    CONTEXT_LIMIT_TOKENS,
    QUERY_STREAM_STAGE_TIMEOUT_SECONDS,
    QUERY_TOTAL_TIMEOUT_SECONDS,
)
from rag.core.agent import extract_answer_from_state as _extract_answer_from_state
from rag.core.chroma_query import ChromaQueryTimeout
from rag.core.embeddings import open_query_embeddings
from rag.core.observability import ActiveQueryTracker, log_retained_conversations
from rag.core.retriever import (
    bm25_index_is_empty,
    close_retrievers,
    init_retrievers,
    open_chroma_query,
    retriever_initialization_scope,
)

# Timeout corto por defecto para el chequeo de base de datos en /api/ready
# — una base de datos colgada no debe bloquear el readiness probe
# indefinidamente. Como constante de módulo para que las pruebas puedan
# ejercer el timeout real sin esperarlo (pasando un valor pequeño explícito
# a `_check_database_ready`).
READY_DB_TIMEOUT_SECONDS = 2.0

# ── Singleton del grafo ─────────────────────────────────────────────────────

_graph: Any = None
logger = logging.getLogger(__name__)

# Gauge de consultas en curso, sin contenido de negocio (ver
# rag.core.observability). Un único proceso, un único tracker de módulo.
ACTIVE_QUERIES = ActiveQueryTracker()

# Lock por conversación (ver rag.api.conversation_lock) — serializa turnos
# concurrentes sobre el MISMO thread_id, demostrado necesario por un test
# de interleaving real. No serializa entre conversaciones distintas.
CONVERSATION_LOCKS = ConversationLockRegistry()


def get_graph() -> Any:
    if _graph is None:
        raise RuntimeError("El grafo no ha sido compilado. Verifica el lifespan de la app.")
    return _graph


def _is_ephemeral_query(request: QueryRequest) -> bool:
    """``True`` si el checkpoint de esta consulta es basura de un solo uso.

    ``_make_config`` genera un ``thread_id`` aleatorio cuando ni
    ``conversation_id`` ni ``thread_id`` vienen en la request (ver su
    docstring): ese identificador nunca se devuelve al cliente en
    ``QueryResponse``/eventos SSE, así que ninguna solicitud futura puede
    volver a referenciarlo — a diferencia de una conversación con
    ``conversation_id`` (persistida en la base de datos, limpiada al
    borrarla — A3.2) o con ``thread_id`` explícito (memoria multi-turno
    efímera pero intencional: el cliente SÍ puede volver a usarlo). Sin este
    chequeo, cada consulta de una sola vez sin memoria deja un checkpoint
    huérfano en ``MemorySaver.storage`` para siempre — una fuga de memoria
    del proceso sin ningún ciclo de vida que la limite.
    """
    return request.conversation_id is None and request.thread_id is None


async def _cleanup_ephemeral_checkpoint(graph: Any, request: QueryRequest, thread_id: str) -> None:
    """Borra el checkpoint de una consulta efímera (ver ``_is_ephemeral_query``).

    Se llama siempre desde un ``finally`` — éxito, error de negocio o
    cancelación — porque en los tres casos el checkpoint es igualmente
    irrecuperable para el cliente. ``adelete_thread`` es idempotente (no-op
    si el thread nunca llegó a escribir un checkpoint), así que es seguro
    llamarlo incluso si la consulta falló antes de invocar el grafo.

    C2 — un fallo de ``adelete_thread`` (backend del checkpointer caído,
    error interno de LangGraph, lo que sea) se captura y se registra aquí
    mismo, sin dejarlo propagar: antes, al no tener manejo propio, esta
    función se invocaba dentro de un ``finally`` plano en ambos endpoints —
    una excepción aquí reemplazaba en silencio (semántica de Python) el
    valor de retorno o la excepción original que ese ``finally`` estaba
    terminando de propagar, descartando una respuesta ya exitosa o
    sustituyendo el error real por uno de limpieza sin relación. Solo se
    captura ``Exception``: ``asyncio.CancelledError`` hereda de
    ``BaseException`` en Python 3.8+, así que una cancelación real sigue
    propagándose sin que este ``except`` la intercepte ni la silencie.

    v1.2/C2 — el warning NO usa ``exc_info=True``: el mensaje de la
    excepción (o su traceback formateado) puede contener, sin que este
    código lo controle, cualquier valor que el backend del checkpointer
    haya decidido incluir — potencialmente el propio ``thread_id`` u otro
    identificador interno, si ese backend los interpola en su excepción. En
    vez de arriesgarse a filtrar eso al log, se registra únicamente un
    evento fijo más el nombre de la clase de la excepción
    (``type(exc).__name__``, nunca su mensaje) — suficiente señal operativa
    para saber que la limpieza falló y de qué tipo de error se trató, sin
    exponer ``thread_id``, contenido de negocio (pregunta/respuesta) ni
    ningún dato interpolado por una dependencia externa.
    """
    if not _is_ephemeral_query(request):
        return
    try:
        await graph.checkpointer.adelete_thread(thread_id)
    except Exception as exc:
        logger.warning("ephemeral_checkpoint_cleanup_failed error_type=%s", type(exc).__name__)


# ── Lifespan ───────────────────────────────────────────────────────────────


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Inicializa SQL, recuperadores y el grafo con MemorySaver al arrancar.

    La precarga usa el SDK de Chroma para el vectorstore y la instantánea BM25.
    Los contextos HTTP asíncronos de búsqueda y embeddings, cuando se abren,
    pertenecen a este lifespan y se inyectan en el grafo.

    El finally libera las referencias al grafo e intenta cerrar los contextos
    abiertos, descartar recuperadores y disponer el motor SQL, incluso si falla
    el arranque. El alcance de close_retrievers() se documenta en esa función.
    Cancelar la espera de asyncio.to_thread(init_retrievers) no detiene su hilo.
    La identidad se captura antes del despacho: el cierre invalida sus futuras
    publicaciones y una salida normal se valida antes de continuar al grafo.
    """
    import asyncio

    from rag.api.database import engine, init_db
    from rag.core.agent import build_graph

    global _graph
    resources = AsyncExitStack()
    try:
        await init_db()
        with retriever_initialization_scope():
            await asyncio.to_thread(init_retrievers)
        chroma_query = await resources.enter_async_context(open_chroma_query())
        if chroma_query is None:
            _graph = build_graph(chroma_query=None)
        else:
            query_embedder = await resources.enter_async_context(open_query_embeddings())
            _graph = build_graph(chroma_query=chroma_query, query_embedder=query_embedder)
        app.state.graph = _graph
        app.state.conversation_locks = CONVERSATION_LOCKS
        yield
    finally:
        _graph = None
        app.state.graph = None
        app.state.conversation_locks = None
        try:
            await resources.aclose()
        finally:
            try:
                close_retrievers()
            finally:
                await engine.dispose()


# ── App ────────────────────────────────────────────────────────────────────


app = FastAPI(
    title="RAG Playas API",
    description=(
        "Sistema de consulta de jurisprudencia y normatividad colombiana relacionada con playas"
    ),
    version="0.2.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.add_middleware(
    AlbClientAddressMiddleware,
    networks=alb_proxy_networks(os.getenv("ALB_TRUSTED_PROXY_CIDRS", "")),
)

app.include_router(auth_router)
app.include_router(conversations_router)
app.include_router(feedback_router)
app.include_router(admin_router)


# ── Routes ─────────────────────────────────────────────────────────────────


@app.get("/api/health")
async def health() -> dict:
    """Liveness check."""
    return {"status": "ok"}


async def _check_database_ready(timeout: float = READY_DB_TIMEOUT_SECONDS) -> bool:
    """Verifica que la base de datos responda una consulta trivial dentro
    de ``timeout`` segundos.

    Solo para uso interno de ``/api/ready``: cualquier fallo (timeout,
    conexión rechazada, credenciales inválidas, lo que sea) se colapsa a
    ``False`` sin propagar la excepción ni su mensaje — no debe filtrarse
    ningún detalle de infraestructura (host, credenciales) a quien consulta
    el endpoint.
    """
    from sqlalchemy import text

    from rag.api.database import async_session_factory

    async def _ping() -> None:
        async with async_session_factory() as session:
            await session.execute(text("SELECT 1"))

    try:
        await asyncio.wait_for(_ping(), timeout=timeout)
    except Exception:
        return False
    return True


@app.get("/api/ready")
async def ready() -> JSONResponse:
    """Readiness check (T2.5): a diferencia de ``/api/health`` (liveness,
    siempre ``{"status": "ok"}`` si el proceso responde), este endpoint
    verifica que las dependencias necesarias para atender una consulta estén
    realmente disponibles:

    - ``graph_compiled``  — el grafo LangGraph ya terminó de compilarse en
      el lifespan de arranque.
    - ``index_not_empty`` — el índice BM25 se inicializó con un corpus no
      vacío. Se apoya en ``retriever.bm25_index_is_empty()`` (expuesta desde
      T2.1 justo con este propósito), pero SOLO se evalúa cuando el grafo ya
      compiló: ``bm25_index_is_empty()`` devuelve ``False`` tanto si el
      índice tiene contenido como si aún no se inicializó (ver su
      docstring), así que evaluarla antes de que el lifespan termine
      reportaría un falso "no vacío".
    - ``database``        — una consulta trivial a la base de datos responde
      dentro de un timeout corto (no bloquea el probe si la base está
      caída/colgada).

    No invoca ningún LLM ni el grafo (nunca llama a ``graph.ainvoke`` /
    ``graph.astream``). No expone detalles de infraestructura ni mensajes de
    excepción: solo booleanos por chequeo. Devuelve 200 si todos los
    chequeos pasan, 503 si falta alguno.

    C9 — alcance real, para que no se lea como más de lo que es: NINGUNO de
    los tres chequeos llama a ChromaDB ni a Ollama en el momento de la
    consulta. ``graph_compiled`` e ``index_not_empty`` reflejan el estado de
    la conexión a Chroma y del snapshot BM25 tomados una única vez durante
    el arranque (``lifespan``) — si Chroma u Ollama se caen DESPUÉS de que
    el proceso ya inició, este endpoint sigue reportando "ready" hasta que
    una consulta real falle. No se añade ningún ping periódico real a esos
    servicios (fuera de alcance de este plan de correcciones): esto es
    documentación de un comportamiento existente, no un cambio de
    comportamiento.
    """
    graph_compiled = _graph is not None
    checks = {
        "graph_compiled": graph_compiled,
        "index_not_empty": graph_compiled and not bm25_index_is_empty(),
        "database": await _check_database_ready(),
    }
    is_ready = all(checks.values())
    return JSONResponse(
        status_code=200 if is_ready else 503,
        content={"status": "ready" if is_ready else "not_ready", "checks": checks},
    )


def _query_response(state: dict) -> QueryResponse:
    return QueryResponse(
        answer=_clean_answer(_extract_answer_from_state(state)),
        sources=_docs_to_source_groups(state.get("sources") or []),
        enriched_query=state.get("enriched_query"),
        query_route=state.get("query_route"),
        context_tokens=_estimate_context_tokens(state.get("messages", [])),
        context_limit=CONTEXT_LIMIT_TOKENS,
    )


async def _discard_unsaved_turn(graph: Any, thread_id: str) -> None:
    """Restore SQL as the source of history after an unsuccessful turn."""
    with CancelScope(shield=True):
        try:
            await graph.checkpointer.adelete_thread(thread_id)
        except Exception as exc:
            logger.warning(
                "unsaved_turn_checkpoint_cleanup_failed error_type=%s", type(exc).__name__
            )


@app.post("/api/query", response_model=QueryResponse)
async def query(
    request: QueryRequest,
    user: dict = Depends(get_query_user),
) -> QueryResponse:
    """Consulta jurídica completa (respuesta JSON).

    Ejecuta el agente LangGraph hasta completar el ciclo enrich → retrieve → generate.
    Soporta memoria multi-turno si se proporciona `thread_id`.
    """
    graph = get_graph()
    config = _make_config(user["sub"], request.conversation_id, request.thread_id)
    thread_id = config["configurable"]["thread_id"]

    # El lock de conversación se adquiere PRIMERO, y el slot de
    # backpressure DESPUÉS, justo antes del trabajo que consume recursos:
    # en el orden inverso, una segunda solicitud de una conversación que ya
    # tiene un turno en curso reservaría un slot global de backpressure
    # solo para quedarse esperando el lock de SU conversación — sin hacer
    # ningún trabajo real — restándole capacidad a conversaciones
    # independientes. Con este orden, esperar el lock nunca consume un
    # slot; si backpressure rechaza con 503 una vez adquirido el lock, la
    # salida de este `async with` lo libera de inmediato (sin código
    # especial: es la propagación normal de la excepción). Mismo orden en
    # /api/query/stream — evita tanto la falta de equidad como un futuro
    # deadlock por orden inconsistente entre los dos endpoints.
    async with CONVERSATION_LOCKS.hold(thread_id):
        async with backpressure.slot():
            with ACTIVE_QUERIES.track():
                unsaved_turn = False
                try:
                    async with asyncio.timeout(QUERY_TOTAL_TIMEOUT_SECONDS):
                        initial_messages = await _get_initial_messages(
                            graph,
                            config,
                            request.conversation_id,
                            request.question,
                            user["sub"],
                            request.current_message_id,
                        )
                        replay = await saved_answer(request, user["sub"])
                        if replay is not None:
                            return replay
                        unsaved_turn = request.current_message_id is not None
                        final_state = await graph.ainvoke(
                            _build_graph_input(request, initial_messages),
                            config=config,
                        )
                        response = await persist_answer(
                            request, user["sub"], _query_response(final_state)
                        )
                        unsaved_turn = False
                        return response
                except TimeoutError as exc:
                    # Presupuesto compartido de hidratación y grafo, posterior
                    # al lock/plaza; no es un SLA de autenticación, espera o cierre SQL.
                    if isinstance(exc, ChromaQueryTimeout):
                        logger.warning("chroma_query_timeout")
                    else:
                        logger.warning(
                            "query_total_timeout timeout_seconds=%.1f",
                            QUERY_TOTAL_TIMEOUT_SECONDS,
                        )
                    raise HTTPException(
                        status_code=504,
                        detail="La consulta superó el tiempo máximo permitido.",
                    ) from exc
                except Exception as exc:
                    if isinstance(exc, HTTPException):
                        raise
                    logger.error("query_failed error_type=%s", type(exc).__name__)
                    raise HTTPException(
                        status_code=500,
                        detail="No fue posible procesar la consulta.",
                    ) from exc
                finally:
                    # Limpieza ANTES del log de retención, para que ese conteo
                    # ya refleje el estado sin la basura de un solo uso (A3.1).
                    if unsaved_turn:
                        await _discard_unsaved_turn(graph, thread_id)
                    await _cleanup_ephemeral_checkpoint(graph, request, thread_id)
                    log_retained_conversations(graph.checkpointer)


class _ResourceManagedStreamingResponse(StreamingResponse):
    """Cierra el cuerpo SSE y los recursos ante fallos de envío ASGI.

    Si el envío se interrumpe después de un evento, el generador puede
    estar suspendido y todavía tener trabajo activo en el grafo. Si falla
    antes del primer evento, el generador puede no haber empezado y el
    stack sigue siendo responsable de liberar el lock y la plaza.
    """

    def __init__(self, *args: Any, resource_stack: AsyncExitStack, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._resource_stack = resource_stack

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            with CancelScope(shield=True):
                try:
                    close_body = getattr(self.body_iterator, "aclose", None)
                    if close_body is not None:
                        await close_body()
                finally:
                    await self._resource_stack.aclose()


@app.post(
    "/api/query/stream",
    # Corrige SOLO la documentación OpenAPI de esta ruta — sin
    # `response_model`/anotación de retorno, FastAPI declararía por
    # defecto el 200 como `application/json` con un schema vacío (`{}`),
    # aunque en tiempo de ejecución esta ruta siempre responde con
    # `media_type="text/event-stream"` (ver `_ResourceManagedStreamingResponse`
    # más abajo). `response_class=StreamingResponse` es solo una pista para
    # que FastAPI genere el 200 por defecto sin el `application/json` vacío
    # de su fallback habitual — la función igual retorna directamente su
    # propia `_ResourceManagedStreamingResponse` (subclase de
    # `StreamingResponse`), así que el comportamiento real no cambia.
    # `responses` amplía esa entrada 200 con el media type real; no pisa el
    # 422 que FastAPI ya agrega por el body validado.
    response_class=StreamingResponse,
    responses={
        200: {
            "description": "Successful Response",
            "content": {"text/event-stream": {"schema": {"type": "string"}}},
        }
    },
)
async def query_stream(
    request: QueryRequest,
    user: dict = Depends(get_query_user),
):
    """Streaming SSE: emite estados y luego la respuesta validada en fragmentos.

    Formato de eventos SSE:
      data: {"type": "token",   "content": "<fragmento>"}
      data: {"type": "sources", "sources": [...], "enriched_query": "..."}
      data: [DONE]

    Los índices de cita se comprueban antes de exponer la respuesta; ese control
    no acredita por sí solo el respaldo semántico de sus afirmaciones. Al finalizar
    se envían las fuentes y la consulta enriquecida.
    """
    graph = get_graph()
    config = _make_config(user["sub"], request.conversation_id, request.thread_id)
    thread_id = config["configurable"]["thread_id"]

    # El lock de conversación y el slot de backpressure se adquieren aquí
    # (antes de la hidratación) y se liberan al final de
    # event_generator() — deliberadamente NO se resuelve todo antes del
    # StreamingResponse, porque _get_initial_messages() debe poder seguir
    # lanzando su HTTPException (404/422, o 503 de backpressure) ANTES de
    # que exista el StreamingResponse; solo necesitan cubrir desde aquí
    # hasta que termine el streaming. Ambos recursos se registran en el
    # mismo AsyncExitStack (hold() es un context manager async como
    # backpressure.slot()) — se entra en un scope y se cierra en otro, y
    # aclose() los libera en orden inverso ante cualquier salida (éxito,
    # excepción o cancelación), sin necesidad de llevar la cuenta manual de
    # qué se adquirió.
    #
    # Lock PRIMERO, backpressure DESPUÉS — mismo orden que /api/query, y
    # por el mismo motivo: esperar el lock de conversación no debe
    # consumir un slot global. Si backpressure rechaza con 503 tras haber
    # adquirido el lock, el `except` de abajo cierra el stack (libera el
    # lock) antes de relanzar.
    resource_stack = AsyncExitStack()
    try:
        await resource_stack.enter_async_context(CONVERSATION_LOCKS.hold(thread_id))
        await resource_stack.enter_async_context(backpressure.slot())
    except BaseException:
        await resource_stack.aclose()
        raise
    loop = asyncio.get_running_loop()
    preparation_deadline = loop.time() + QUERY_STREAM_STAGE_TIMEOUT_SECONDS
    try:
        async with asyncio.timeout_at(preparation_deadline):
            initial_messages = await _get_initial_messages(
                graph,
                config,
                request.conversation_id,
                request.question,
                user["sub"],
                request.current_message_id,
            )
    except TimeoutError as exc:
        await resource_stack.aclose()
        raise HTTPException(
            status_code=504,
            detail="La consulta superó el tiempo máximo permitido.",
        ) from exc
    except BaseException:
        await resource_stack.aclose()
        raise

    async def event_generator() -> AsyncGenerator[str, None]:
        with ACTIVE_QUERIES.track():
            stream_iterator = None
            unsaved_turn = False
            try:
                async with asyncio.timeout_at(preparation_deadline):
                    response = await saved_answer(request, user["sub"])
                replayed = response is not None
                if response is None:
                    # La generación se valida dentro del grafo antes de exponerla. Por eso
                    # conservamos el último snapshot de este stream y emitimos su texto validado.
                    values: dict[str, Any] = {}
                    # El primer evento del grafo comparte plazo con la preparación;
                    # values también cuenta. Después se limita cada lectura, no
                    # el stream completo ni la duración de los envíos ASGI.
                    if loop.time() >= preparation_deadline:
                        raise TimeoutError
                    unsaved_turn = request.current_message_id is not None
                    stream_iterator = graph.astream(
                        _build_graph_input(request, initial_messages),
                        config=config,
                        stream_mode=["values", "custom"],
                    ).__aiter__()
                    first_event = True
                    while True:
                        timeout = QUERY_STREAM_STAGE_TIMEOUT_SECONDS
                        if first_event:
                            timeout = preparation_deadline - loop.time()
                            if timeout <= 0:
                                raise TimeoutError
                        # Completa el cierre del grafo aun si ASGI cancela el stream.
                        next_event = asyncio.ensure_future(anext(stream_iterator))
                        try:
                            mode, payload = await asyncio.wait_for(
                                asyncio.shield(next_event),
                                timeout=timeout,
                            )
                        except StopAsyncIteration:
                            break
                        finally:
                            if not next_event.done():
                                next_event.cancel()
                                with CancelScope(shield=True):
                                    await asyncio.gather(next_event, return_exceptions=True)
                        first_event = False
                        if mode == "custom":
                            # Eventos de estado emitidos por los nodos
                            if isinstance(payload, dict) and payload.get("type") == "status":
                                event = json.dumps(payload)
                                yield f"data: {event}\n\n"
                        elif mode == "values" and isinstance(payload, dict):
                            values = payload

                    async with asyncio.timeout(QUERY_STREAM_STAGE_TIMEOUT_SECONDS):
                        response = await persist_answer(
                            request, user["sub"], _query_response(values)
                        )
                    unsaved_turn = False
                for start in range(0, len(response.answer), 120):
                    event = json.dumps(
                        {"type": "token", "content": response.answer[start : start + 120]}
                    )
                    yield f"data: {event}\n\n"

                payload = response.model_dump(exclude={"answer", "assistant_message_id"})
                if response.assistant_message_id is not None:
                    payload["assistant_message_id"] = response.assistant_message_id
                if replayed:
                    # Replay preserves the answer and its sources, not transient metrics.
                    payload.pop("context_tokens")
                    payload.pop("context_limit")
                event = json.dumps({"type": "sources", **payload})
                yield f"data: {event}\n\n"

                yield "data: [DONE]\n\n"

            except TimeoutError as exc:
                # Expiró el plazo inicial o la espera de un nuevo evento del grafo.
                if isinstance(exc, ChromaQueryTimeout):
                    logger.warning("chroma_query_timeout")
                else:
                    logger.warning(
                        "query_stream_stage_timeout timeout_seconds=%.1f",
                        QUERY_STREAM_STAGE_TIMEOUT_SECONDS,
                    )
                event = json.dumps(
                    {
                        "type": "error",
                        "detail": "La consulta superó el tiempo máximo de espera de una etapa.",
                    }
                )
                yield f"data: {event}\n\n"
            except Exception as exc:
                logger.error("query_stream_failed error_type=%s", type(exc).__name__)
                event = json.dumps(
                    {"type": "error", "detail": "No fue posible procesar la consulta."}
                )
                yield f"data: {event}\n\n"
            finally:
                # Una desconexión cancela el scope ASGI. El cierre del grafo,
                # checkpoint y controles de concurrencia depende de este bloque.
                with CancelScope(shield=True):
                    try:
                        close_stream = getattr(stream_iterator, "aclose", None)
                        if close_stream is not None:
                            await close_stream()
                    finally:
                        try:
                            if unsaved_turn:
                                await _discard_unsaved_turn(graph, thread_id)
                            await _cleanup_ephemeral_checkpoint(graph, request, thread_id)
                            log_retained_conversations(graph.checkpointer)
                        finally:
                            await resource_stack.aclose()

    return _ResourceManagedStreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
        resource_stack=resource_stack,
    )
