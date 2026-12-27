"""Comparación offline de la recuperación entre paquetes Gold A, sin LLM.

Uso (desde ``rag/``)::

    uv run python -m evaluation.comparar_gold --salida /tmp/comparar-gold

Con el control contra la colección de la que salieron las listas archivadas
(servir antes una copia con ``chroma run --path COPIA --port 8011``)::

    uv run python -m evaluation.comparar_gold --salida /tmp/comparar-gold \
        --captura http://127.0.0.1:8011/rag_playas --continuar-sin-paridad

Carga cada paquete desde su ``GOLD_A.jsonl.gz`` (verificando las huellas de su
manifiesto) y recupera con el código de **producción**: ``_get_bm25_base``,
``vigencia_scope``, ``get_ensemble_retriever`` y su fusión RRF. Solo se sustituyen
dos piezas, las que en producción hablan con Chroma:

- la lectura de la colección sale del JSONL del paquete;
- el carril vectorial es **coseno exacto** sobre los vectores del paquete, no el
  HNSW de Chroma, y aplica ``TemporalScope.permits`` en lugar de ``where()``.
  ``--control-hnsw`` repite todo con un Chroma en memoria y ``where()`` para
  medir la diferencia.

Los vectores de consulta se calculan una sola vez con el Ollama local, por el
contrato de producción (``OllamaEmbeddings.embed_query``), y quedan en un archivo
de caché con el digest del modelo y la versión de Ollama.

Antes de comparar exige **paridad**: con el paquete de
``data/rrf-referencia-v1.json`` deben salir las mismas listas BM25, vectoriales y
top 4 archivadas. Si no, se detiene sin escribir comparaciones.

Las listas archivadas **no** salieron de los vectores del paquete sino de una
colección local con los mismos textos y vectores recalculados. Con ``--captura``
(una copia de esa colección servida por Chroma, identificada por la huella de sus
vectores) el control usa su índice. ``--continuar-sin-paridad`` permite comparar
solo si, con la captura, el top 4 y BM25 son idénticos; la salida queda marcada
como sin paridad estricta.

Qué **no** reproduce: el enriquecimiento y el enrutado con LLM (la consulta es la
pregunta tal cual y sin filtro por tipo), las rutas documentales verificadas
(radicado, artículo, adopción de planes) ni la generación.
"""

from __future__ import annotations

import argparse
import dataclasses
import gzip
import hashlib
import importlib.metadata
import json
import math
import subprocess
import sys
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, cast
from urllib.parse import urlsplit

import httpx
import numpy as np
from langchain_core.callbacks import CallbackManagerForRetrieverRun
from langchain_core.documents import Document
from langchain_core.retrievers import BaseRetriever

from evaluation import comparar_rrf as cr
from evaluation.ground_truth_v02 import load_ground_truth_v02
from rag.api.schemas import QueryRequest
from rag.config import OLLAMA_BASE_URL, OLLAMA_EMBEDDING_MODEL
from rag.core import retriever as motor
from rag.core.agent import AgentState, _compose_retrieval_query
from rag.core.embeddings import OllamaEmbeddings
from rag.core.vigencia import (
    CONTROL,
    END,
    START,
    TemporalScope,
    current_evidence_gap,
    parse_cutoff,
)

# En orden cronológico: el de la referencia RRF, r5 y el que despliega corpus.
PAQUETES_POR_DEFECTO = (
    "gold-a-769a847f096b",
    "gold-a-86418c3fce3d",
    "gold-a-f1f52a8d992d",
)
VERSIONES_GOLD = cr.RAIZ_REPO / "data" / "GOLD-VERSIONES.json"
CACHE_POR_DEFECTO = Path.home() / ".cache" / "atlas-eval-r5" / "vectores-consulta.json"
PREGUNTAS_REALES = Path(__file__).resolve().parent / "data" / "preguntas-reales-v1.json"
SEMILLA = 20261207
REPETICIONES = 10000
METRICAS = ("acierto_top4", "acierto_candidatos", "mrr_top4")
# Vectores (6 decimales) de la colección de la que salieron las listas de
# rrf-referencia-v1.json: ``huella.sha256_embeddings_6dec`` del ``carriles.json``
# del barrido que las capturó.
HUELLA_VECTORES_CAPTURA = "f1adebdef8229a051230a9a3c73244f10cfe88a355bbbbc2cfaa5586e587d8f1"


class ErrorComparacion(RuntimeError):
    """Los datos no permiten una comparación válida."""


# --------------------------------------------------------------------------
# Paquetes
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Paquete:
    nombre: str
    gold: cr.Gold
    vectores: np.ndarray  # float32 normalizados, en el orden de ``gold.orden``
    manifiesto: dict[str, Any]

    @property
    def controlado(self) -> bool:
        return any(d.metadata.get(CONTROL) is True for d in self.gold.docs.values())


def _sha256(ruta: Path) -> str:
    with ruta.open("rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


def _normalizar(vectores: Any) -> np.ndarray:
    matriz = np.asarray(vectores, dtype=np.float32)
    return matriz / np.linalg.norm(matriz, axis=-1, keepdims=True)


def cargar_paquete(ruta: Path) -> Paquete:
    """Verifica archivos, conteos y dimensión contra ``manifest.json`` y carga
    fragmentos y vectores."""
    manifiesto = json.loads((ruta / "manifest.json").read_text(encoding="utf-8"))
    for nombre, esperado in manifiesto["files"].items():
        archivo = ruta / nombre
        if archivo.stat().st_size != esperado["bytes"] or _sha256(archivo) != esperado["sha256"]:
            raise ErrorComparacion(f"{ruta.name}: la huella de {nombre} no es la del manifiesto")
    gold = cr.cargar_gold(ruta)
    vectores: dict[str, list[float]] = {}
    tipos: dict[str, int] = {}
    registros = 0
    with gzip.open(ruta / "GOLD_A.jsonl.gz", "rt", encoding="utf-8") as fh:
        for linea in fh:
            fila = json.loads(linea)
            if "__manifest__" in fila:
                continue
            registros += 1
            meta = fila["metadata"]
            tipos[meta["doc_type"]] = tipos.get(meta["doc_type"], 0) + 1
            vectores[str(meta.get("chunk_id", fila["id"]))] = fila["embedding"]
    contenido = manifiesto["content"]
    if (registros, tipos) != (contenido["records"], contenido["doc_types"]):
        raise ErrorComparacion(f"{ruta.name}: los registros no coinciden con el manifiesto")
    matriz = _normalizar([vectores[i] for i in gold.orden])
    if matriz.shape[1] != contenido["dimension"]:
        raise ErrorComparacion(f"{ruta.name}: dimensión de vectores inesperada")
    return Paquete(nombre=gold.nombre, gold=gold, vectores=matriz, manifiesto=manifiesto)


def historicos(paquete: Paquete, corte: str) -> set[str]:
    """Fragmentos cuyo intervalo de vigencia terminó en el corte o antes."""
    limite = parse_cutoff(corte)
    return {
        i
        for i, d in paquete.gold.docs.items()
        if d.metadata.get(CONTROL) is True and d.metadata[END] <= limite
    }


def sin_filtro(paquete: Paquete) -> Paquete:
    """Ablación, **no** es una configuración de producción: el mismo contenido sin
    las marcas de vigencia, para separar el efecto del texto del efecto del filtro."""
    marcas = (CONTROL, START, END)
    docs = {
        i: Document(
            page_content=d.page_content,
            metadata={k: v for k, v in d.metadata.items() if k not in marcas},
        )
        for i, d in paquete.gold.docs.items()
    }
    return dataclasses.replace(
        paquete,
        nombre=f"{paquete.nombre}-sin-filtro",
        gold=dataclasses.replace(paquete.gold, docs=docs),
    )


# --------------------------------------------------------------------------
# Recuperación por el camino de producción
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Perfil:
    k: int
    k_candidates: int
    peso_bm25: float
    peso_vector: float
    c: int


def perfil_produccion() -> Perfil:
    """``k``/``k_candidates`` de la petición HTTP; pesos y ``c`` del recuperador."""
    campos = QueryRequest.model_fields
    return Perfil(
        k=campos["k"].default,
        k_candidates=campos["k_candidates"].default,
        peso_bm25=cr.PESO_BM25_VIGENTE,
        peso_vector=cr.PESO_VECTOR_VIGENTE,
        c=cr.C_VIGENTE,
    )


BuscarVector = Callable[[Paquete, Sequence[float], int, TemporalScope | None], list[str]]


def coseno_exacto(
    paquete: Paquete, vector: Sequence[float], k: int, ambito: TemporalScope | None
) -> list[str]:
    similitud = paquete.vectores @ _normalizar(vector)
    elegidos: list[str] = []
    for n in np.argsort(-similitud, kind="stable"):
        if len(elegidos) >= k:
            break
        ident = paquete.gold.orden[n]
        if ambito is None or ambito.permits(paquete.gold.docs[ident]):
            elegidos.append(ident)
    return elegidos


class _CarrilVectorial(BaseRetriever):
    buscar: Callable[[str], list[Document]]

    def _get_relevant_documents(
        self, query: str, *, run_manager: CallbackManagerForRetrieverRun
    ) -> list[Document]:
        del run_manager
        return self.buscar(query)


@contextmanager
def en_produccion(
    paquete: Paquete,
    vectores: dict[str, list[float]],
    corte: str,
    buscar_vector: BuscarVector = coseno_exacto,
) -> Iterator[None]:
    """Apunta ``rag.core.retriever`` al paquete y lo restaura al salir."""

    def cargar_docs() -> list[Document]:
        return [paquete.gold.docs[i] for i in paquete.gold.orden]

    def carril(
        k: int = 3,
        doc_types: list[str] | None = None,
        *,
        vigencia: TemporalScope | None = None,
        **_: Any,
    ) -> BaseRetriever:
        if doc_types:
            raise ErrorComparacion("el carril vectorial local no filtra por doc_type")

        def buscar(consulta: str) -> list[Document]:
            ids = buscar_vector(paquete, vectores[consulta], k, vigencia)
            return [paquete.gold.docs[i] for i in ids]

        return _CarrilVectorial(buscar=buscar)

    sustitutos: dict[str, Any] = {
        "_bm25_base": None,
        "load_all_docs_from_chroma": cargar_docs,
        "get_vector_retriever": carril,
        "VIGENCIA_FECHA_CORTE": corte,
    }
    originales = {nombre: getattr(motor, nombre) for nombre in sustitutos}
    try:
        for nombre, valor in sustitutos.items():
            setattr(motor, nombre, valor)
        motor._get_bm25_base()  # vigencia_scope lee el corpus ya indexado
        yield
    finally:
        for nombre, valor in originales.items():
            setattr(motor, nombre, valor)


@dataclass(frozen=True)
class Recuperacion:
    bm25: list[str]
    vector: list[str]
    top: list[str]
    sin_recuperacion: str | None  # motivo por el que producción no recupera


def consulta_de(pregunta: str) -> str:
    """La consulta que arma el grafo cuando no hay reformulación."""
    return _compose_retrieval_query(cast(AgentState, {"question": pregunta}))


def _ids(docs: Sequence[Document]) -> list[str]:
    return [str(d.metadata["chunk_id"]) for d in docs]


def recuperar(
    paquete: Paquete,
    preguntas: dict[str, str],
    vectores: dict[str, list[float]],
    corte: str,
    buscar_vector: BuscarVector = coseno_exacto,
) -> dict[str, Recuperacion]:
    perfil = perfil_produccion()
    salida: dict[str, Recuperacion] = {}
    with en_produccion(paquete, vectores, corte, buscar_vector):
        for ident, pregunta in preguntas.items():
            ambito, controlados = motor.vigencia_scope()
            if ambito is not None:
                motivo = current_evidence_gap(pregunta, ambito, controlados)
                if motivo is not None:
                    salida[ident] = Recuperacion([], [], [], motivo)
                    continue
            hibrido = motor.get_ensemble_retriever(
                k=perfil.k, k_candidates=perfil.k_candidates, vigencia=ambito
            )
            consulta = consulta_de(pregunta)
            bm25, vector = (_ids(r.invoke(consulta)) for r in hibrido.retrievers)
            salida[ident] = Recuperacion(bm25, vector, _ids(hibrido.invoke(consulta)), None)
    return salida


def rangos(
    paquete: Paquete,
    pregunta: str,
    vectores: dict[str, list[float]],
    corte: str,
    esperados: set[str] | frozenset[str],
) -> dict[str, int | None]:
    """Mejor puesto (desde 1) de un documento esperado en cada carril completo."""
    consulta = consulta_de(pregunta)

    def puesto(ids: Sequence[str]) -> int | None:
        for n, ident in enumerate(ids, start=1):
            if cr.titulo(paquete.gold.docs[ident]) in esperados:
                return n
        return None

    with en_produccion(paquete, vectores, corte):
        ambito, _ = motor.vigencia_scope()
        total = len(paquete.gold.orden)
        bm25 = motor.get_bm25_retriever(k=total).model_copy(update={"vigencia": ambito})
        return {
            "bm25": puesto(_ids(bm25.invoke(consulta))),
            "vector": puesto(coseno_exacto(paquete, vectores[consulta], total, ambito)),
        }


def carril_chroma(coleccion: Any) -> BuscarVector:
    """Carril vectorial sobre el índice de una colección de Chroma, con ``where()``."""

    def buscar(
        _: Paquete, vector: Sequence[float], k: int, ambito: TemporalScope | None
    ) -> list[str]:
        res = coleccion.query(
            query_embeddings=[list(vector)],
            n_results=k,
            where=ambito.where() if ambito else None,
            include=[],
        )
        return list(res["ids"][0])

    return buscar


def hnsw_desplegado() -> dict[str, Any]:
    """Configuración del índice que declara el despliegue del Gold vigente."""
    versiones = json.loads(VERSIONES_GOLD.read_text(encoding="utf-8"))
    return dict(versiones["indice"]["configuracion_indice"]["hnsw"])


def carril_hnsw(paquete: Paquete) -> BuscarVector:
    """Carril vectorial con HNSW de Chroma **en memoria** y el ``where()`` real,
    con la configuración del índice que declara el despliegue."""
    import chromadb
    from chromadb.config import Settings

    cliente = chromadb.EphemeralClient(settings=Settings(anonymized_telemetry=False))
    coleccion = cliente.create_collection(
        name=f"control-{paquete.nombre}"[:60],
        configuration=cast(Any, {"hnsw": hnsw_desplegado()}),
        embedding_function=None,
    )
    claves = ("chunk_id", CONTROL, START, END, "articulo", "vigencia_articulo_relacionado")
    orden = paquete.gold.orden
    for inicio in range(0, len(orden), 1000):
        lote = orden[inicio : inicio + 1000]
        coleccion.add(
            ids=lote,
            embeddings=paquete.vectores[inicio : inicio + 1000],
            metadatas=[
                {
                    k: paquete.gold.docs[i].metadata[k]
                    for k in claves
                    if k in paquete.gold.docs[i].metadata
                }
                for i in lote
            ],
        )

    return carril_chroma(coleccion)


# --------------------------------------------------------------------------
# Colección capturada
# --------------------------------------------------------------------------


def huella_vectores(filas: Iterable[tuple[str, Sequence[float]]]) -> str:
    """SHA-256 de (id, vector a 6 decimales) ordenados por id, como en el barrido."""
    h = hashlib.sha256()
    for ident, vector in sorted(filas, key=lambda f: f[0]):
        numeros = ",".join(f"{round(float(x), 6):.6f}" for x in vector)
        h.update((ident + "\x1f" + numeros + "\x1e").encode())
    return h.hexdigest()


@dataclass(frozen=True)
class Captura:
    coleccion: Any
    vectores: np.ndarray  # normalizados, en el orden de ``gold.orden``
    huella_vectores: str


def leer_captura(coleccion: Any, paquete: Paquete, huella_esperada: str | None = None) -> Captura:
    """Exige que la colección tenga los textos y metadatos del paquete y los
    vectores de la huella archivada."""
    ids: list[str] = []
    textos: list[str] = []
    metadatos: list[dict[str, Any]] = []
    vectores: list[Sequence[float]] = []
    for inicio in range(0, coleccion.count(), 2000):
        lote = coleccion.get(
            include=["documents", "metadatas", "embeddings"], limit=2000, offset=inicio
        )
        ids += lote["ids"]
        textos += lote["documents"]
        metadatos += lote["metadatas"]
        vectores += list(lote["embeddings"])
    if cr.huella_filas(zip(ids, textos, metadatos, strict=True)) != paquete.gold.huella:
        raise ErrorComparacion("Captura: los textos o metadatos no son los del paquete")
    huella = huella_vectores(zip(ids, vectores, strict=True))
    if huella != (huella_esperada or HUELLA_VECTORES_CAPTURA):
        raise ErrorComparacion(f"Captura: vectores con huella {huella[:16]}, no la archivada")
    por_id = dict(zip(ids, vectores, strict=True))
    if set(por_id) != set(paquete.gold.orden):
        raise ErrorComparacion("Captura: los ids no son los chunk_id del paquete")
    return Captura(coleccion, _normalizar([por_id[i] for i in paquete.gold.orden]), huella)


def _coleccion_remota(url: str) -> Any:
    """``http://host:puerto/colección`` de un Chroma que sirve una **copia**."""
    import chromadb
    from chromadb.config import Settings

    partes = urlsplit(url)
    cliente = chromadb.HttpClient(
        host=partes.hostname or "127.0.0.1",
        port=partes.port or 8000,
        settings=Settings(anonymized_telemetry=False),
    )
    return cliente.get_collection(partes.path.strip("/"), embedding_function=None)


def distancia_vectores(paquete: Paquete, captura: Captura) -> dict[str, Any]:
    """Cuánto se separan los vectores del paquete de los capturados."""
    cosenos = (paquete.vectores * captura.vectores).sum(axis=1)
    return {
        "total": len(cosenos),
        "distintos": int((1 - cosenos > 1e-6).sum()),
        "coseno_minimo": float(cosenos.min()),
        "coseno_mediano": float(np.median(cosenos)),
    }


def brecha_similitud(
    paquete: Paquete, vector: Sequence[float], archivado: list[str], recalculado: list[str]
) -> float:
    """Mayor diferencia de coseno entre los fragmentos que ocupan el mismo puesto."""
    similitud = paquete.vectores @ _normalizar(vector)
    pos = {i: n for n, i in enumerate(paquete.gold.orden)}
    return max(
        (
            abs(float(similitud[pos[a]] - similitud[pos[b]]))
            for a, b in zip(archivado, recalculado, strict=False)
            if a != b
        ),
        default=0.0,
    )


def puede_comparar(estricta: bool, top4_captura: bool | None, forzar: bool) -> bool:
    """Sin paridad estricta solo se compara si se pide y la captura reproduce el top 4."""
    return estricta or (forzar and top4_captura is True)


# --------------------------------------------------------------------------
# Vectores de consulta
# --------------------------------------------------------------------------


def _identidad_ollama() -> dict[str, str]:
    with httpx.Client(base_url=OLLAMA_BASE_URL, timeout=30) as http:
        modelos = http.get("/api/tags").raise_for_status().json()["models"]
        version = http.get("/api/version").raise_for_status().json()["version"]
    for modelo in modelos:
        if modelo["name"] == OLLAMA_EMBEDDING_MODEL:
            return {"digest": modelo["digest"], "ollama_version": version}
    raise ErrorComparacion(f"Ollama no tiene el modelo {OLLAMA_EMBEDDING_MODEL}")


def _dispositivo_ollama() -> str:
    """Dónde quedó cargado el modelo: el resultado numérico depende de ello."""
    with httpx.Client(base_url=OLLAMA_BASE_URL, timeout=30) as http:
        cargados = http.get("/api/ps").raise_for_status().json()["models"]
    for modelo in cargados:
        if modelo["name"] == OLLAMA_EMBEDDING_MODEL:
            if not modelo["size_vram"]:
                return "cpu"
            return "gpu" if modelo["size_vram"] >= modelo["size"] else "mixto"
    return "desconocido"


def _clave(texto: str) -> str:
    return hashlib.sha256(texto.encode()).hexdigest()


def leer_vectores(cache: Path, textos: Sequence[str]) -> tuple[dict[str, list[float]], str]:
    """Vectores de una caché ya calculada, sin llamar a Ollama."""
    datos = json.loads(cache.read_text(encoding="utf-8"))
    try:
        vectores = {t: datos["vectores"][_clave(t)] for t in textos}
    except KeyError as exc:
        raise ErrorComparacion(f"{cache}: faltan vectores de consulta") from exc
    return vectores, datos.get("dispositivo", "sin registrar")


def vectores_de_consulta(
    textos: Sequence[str],
    *,
    cache: Path,
    digest: str,
    embeber: Callable[[str], list[float]] | None = None,
    identidad: Callable[[], dict[str, str]] = _identidad_ollama,
    dispositivo: Callable[[], str] = _dispositivo_ollama,
) -> dict[str, list[float]]:
    """Vector por consulta, desde la caché; solo llama a Ollama por lo que falte."""
    datos: dict[str, Any] = {}
    if cache.exists():
        datos = json.loads(cache.read_text(encoding="utf-8"))
        if datos["digest"] != digest:
            raise ErrorComparacion(f"{cache}: digest {datos['digest']} distinto del paquete")
    guardados: dict[str, list[float]] = datos.get("vectores", {})

    faltan = [t for t in dict.fromkeys(textos) if _clave(t) not in guardados]
    if faltan:
        actual = identidad()
        if actual["digest"] != digest:
            raise ErrorComparacion(
                f"El modelo de Ollama tiene digest {actual['digest']}, no el del paquete ({digest})"
            )
        if datos and datos["ollama_version"] != actual["ollama_version"]:
            raise ErrorComparacion("La caché es de otra versión de Ollama; usa otro archivo")
        calcular = embeber or OllamaEmbeddings().embed_query
        nuevos = {_clave(texto): calcular(texto) for texto in faltan}
        usado = dispositivo()
        if datos and datos.get("dispositivo") != usado:
            raise ErrorComparacion(
                f"La caché es de otro dispositivo ({datos.get('dispositivo')} ≠ {usado})"
            )
        guardados.update(nuevos)
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(
            json.dumps(
                {
                    "modelo": OLLAMA_EMBEDDING_MODEL,
                    **actual,
                    "dispositivo": usado,
                    "contrato": "POST /api/embeddings {model, prompt}",
                    "vectores": guardados,
                }
            ),
            encoding="utf-8",
        )
    return {t: guardados[_clave(t)] for t in textos}


# --------------------------------------------------------------------------
# Paridad
# --------------------------------------------------------------------------


def paridad(
    referencia: dict[str, Any], paquete: Paquete, recuperado: dict[str, Recuperacion]
) -> list[dict[str, Any]]:
    """Diferencias contra las listas archivadas (BM25, vectorial y top 4, en orden)."""
    cr.verificar_gold(referencia, paquete.gold)
    corte = int(referencia["perfil"]["k_candidates"])
    diferencias: list[dict[str, Any]] = []
    for caso in referencia["casos"]:
        r = recuperado[caso["id"]]
        for carril, archivado, nuevo in (
            ("bm25", caso["bm25"][:corte], r.bm25),
            ("vector", caso["vector"][:corte], r.vector),
            ("top4", caso["top4_observado"], r.top),
        ):
            if archivado != nuevo:
                diferencias.append(
                    {
                        "id": caso["id"],
                        "carril": carril,
                        "archivado": archivado,
                        "recalculado": nuevo,
                    }
                )
    return diferencias


def _listas_iguales(casos: int, diferencias: list[dict[str, Any]]) -> dict[str, int]:
    return {
        carril: casos - sum(d["carril"] == carril for d in diferencias)
        for carril in ("bm25", "vector", "top4")
    }


def informe_de_paridad(
    referencia: dict[str, Any],
    base: Paquete,
    recuperado: dict[str, Recuperacion],
    preguntas: dict[str, str],
    vectores: dict[str, list[float]],
    corte: str,
    control: list[dict[str, Any]],
    url_captura: str | None,
) -> dict[str, Any]:
    """Paridad con los vectores del paquete y, si hay captura, con su índice. La
    paridad que decide es la de la captura: de ahí salieron las listas."""
    n = len(referencia["casos"])
    bm25_mal = [f for f in control if f["estado"] in ("distinto", "empate_en_corte")]

    def diferencias_de(vistos: dict[str, Recuperacion], paquete: Paquete) -> list[dict[str, Any]]:
        filas = paridad(referencia, base, vistos)
        for d in filas:
            if d["carril"] == "vector":
                d["brecha_similitud"] = brecha_similitud(
                    paquete,
                    vectores[consulta_de(preguntas[d["id"]])],
                    d["archivado"],
                    d["recalculado"],
                )
        return filas

    diferencias = diferencias_de(recuperado, base)
    listas = {"vectores del paquete": _listas_iguales(n, diferencias)}
    captura_informe: dict[str, Any] | None = None
    decisivas = diferencias
    if url_captura:
        captura = leer_captura(_coleccion_remota(url_captura), base)
        casos_ref = {c["id"]: preguntas[c["id"]] for c in referencia["casos"]}
        vistos = recuperar(base, casos_ref, vectores, corte, carril_chroma(captura.coleccion))
        decisivas = diferencias_de(vistos, dataclasses.replace(base, vectores=captura.vectores))
        listas["colección capturada"] = _listas_iguales(n, decisivas)
        captura_informe = {
            "url": url_captura,
            "huella_vectores": captura.huella_vectores,
            "vectores_paquete_vs_captura": distancia_vectores(base, captura),
            "diferencias": decisivas,
            "top4_y_bm25_identicos": not bm25_mal
            and not any(d["carril"] in ("bm25", "top4") for d in decisivas),
        }
    return {
        "paquete": base.nombre,
        "huella_referencia": cr.huella_referencia(referencia),
        "casos": n,
        "listas_iguales": listas,
        "diferencias": diferencias,
        "control_captura": captura_informe,
        "control_bm25_top30": {
            "casos": len(control),
            "iguales": sum(f["estado"] == "igual" for f in control),
            "empates_fuera_del_corte": [f["id"] for f in control if f["estado"] == "empate"],
            "distintos_o_en_corte": bm25_mal,
        },
        "paridad": not decisivas and not bm25_mal,
    }


# --------------------------------------------------------------------------
# Métricas
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Caso:
    id: str
    clase: str
    parte: str
    esperados: frozenset[str]


def medidas(
    paquete: Paquete, casos: Sequence[Caso], recuperado: dict[str, Recuperacion]
) -> dict[str, dict[str, float]]:
    """Por documento: acierto en el top 4, en los candidatos (unión de los dos
    carriles) y recíproco del primer puesto acertado en el top 4."""
    salida: dict[str, dict[str, float]] = {}
    for caso in casos:
        r = recuperado[caso.id]

        def esperado(ident: str, caso: Caso = caso) -> bool:
            return cr.titulo(paquete.gold.docs[ident]) in caso.esperados

        primero = next((n for n, i in enumerate(r.top, start=1) if esperado(i)), None)
        salida[caso.id] = {
            "acierto_top4": float(primero is not None),
            "acierto_candidatos": float(any(esperado(i) for i in [*r.bm25, *r.vector])),
            "mrr_top4": 1.0 / primero if primero else 0.0,
        }
    return salida


def _grupos(casos: Sequence[Caso]) -> dict[str, list[str]]:
    grupos = {"total": [c.id for c in casos]}
    for clase in cr.CLASES:
        grupos[clase] = [c.id for c in casos if c.clase == clase]
    for parte in cr.PARTES:
        grupos[parte] = [c.id for c in casos if c.parte == parte]
    for clase in cr.CLASES:
        for parte in cr.PARTES:
            grupos[f"{clase}/{parte}"] = [
                c.id for c in casos if c.clase == clase and c.parte == parte
            ]
    return {nombre: ids for nombre, ids in grupos.items() if ids}


def _ic95(valores: np.ndarray, semilla: int, repeticiones: int) -> list[float]:
    """Percentil bootstrap de la media, remuestreando casos."""
    rng = np.random.default_rng(semilla)
    indices = rng.integers(0, len(valores), (repeticiones, len(valores)))
    bajo, alto = np.percentile(valores[indices].mean(axis=1), [2.5, 97.5])
    return [float(bajo), float(alto)]


def p_signo(ganan: int, pierden: int) -> float:
    """Prueba de signos exacta bilateral (McNemar exacto en datos binarios)."""
    n = ganan + pierden
    if n == 0:
        return 1.0
    cola = sum(math.comb(n, i) for i in range(min(ganan, pierden) + 1)) / 2**n
    return min(1.0, 2 * cola)


def resumen(
    casos: Sequence[Caso],
    valores: dict[str, dict[str, float]],
    semilla: int = SEMILLA,
    repeticiones: int = REPETICIONES,
) -> dict[str, Any]:
    salida: dict[str, Any] = {}
    for grupo, ids in _grupos(casos).items():
        salida[grupo] = {"n": len(ids)}
        for metrica in METRICAS:
            v = np.array([valores[i][metrica] for i in ids])
            salida[grupo][metrica] = {
                "suma": float(v.sum()),
                "media": float(v.mean()),
                "ic95": _ic95(v, semilla, repeticiones),
            }
    return salida


def comparar_medidas(
    casos: Sequence[Caso],
    antes: dict[str, dict[str, float]],
    despues: dict[str, dict[str, float]],
    semilla: int = SEMILLA,
    repeticiones: int = REPETICIONES,
) -> dict[str, Any]:
    """Diferencia pareada (después − antes) con IC95 bootstrap y prueba de signos."""
    salida: dict[str, Any] = {}
    for grupo, ids in _grupos(casos).items():
        salida[grupo] = {"n": len(ids)}
        for metrica in METRICAS:
            d = np.array([despues[i][metrica] - antes[i][metrica] for i in ids])
            ganan = [i for i, x in zip(ids, d, strict=True) if x > 0]
            pierden = [i for i, x in zip(ids, d, strict=True) if x < 0]
            salida[grupo][metrica] = {
                "diferencia": float(d.mean()),
                "ic95": _ic95(d, semilla, repeticiones),
                "ganan": ganan,
                "pierden": pierden,
                "p_signo": p_signo(len(ganan), len(pierden)),
            }
    return salida


def contar_historicos(recuperado: dict[str, Recuperacion], ids: set[str]) -> dict[str, Any]:
    detalle = {q: [i for i in r.top if i in ids] for q, r in recuperado.items()}
    detalle = {q: v for q, v in detalle.items() if v}
    return {
        "preguntas": len(recuperado),
        "preguntas_con_historico": len(detalle),
        "fragmentos_historicos_en_top4": sum(map(len, detalle.values())),
        "detalle": detalle,
    }


def preguntas_reales(ruta: Path) -> dict[str, str]:
    """``id → pregunta``; cada turno de una conversación cuenta por separado."""
    salida: dict[str, str] = {}
    for item in json.loads(ruta.read_text(encoding="utf-8"))["items"]:
        if "turnos" in item:
            for n, turno in enumerate(item["turnos"], start=1):
                salida[f"{item['id']}#{n}"] = turno["pregunta"]
        else:
            salida[item["id"]] = item["pregunta"]
    return salida


# --------------------------------------------------------------------------
# Por qué cambia un caso
# --------------------------------------------------------------------------


def etiquetas(antes: Paquete, despues: Paquete, ident: str, viejos: set[str]) -> list[str]:
    """Qué le pasó a un fragmento entre dos paquetes."""
    if ident not in antes.gold.docs:
        return ["nuevo"]
    marcas = ["histórico (fin de vigencia ≤ corte)"] if ident in viejos else []
    a, b = antes.gold.docs[ident], despues.gold.docs[ident]
    if a.page_content != b.page_content:
        marcas.append("texto cambiado")
    if any(a.metadata.get(k) != b.metadata.get(k) for k in ("keywords_str", "summary")):
        marcas.append("keywords o resumen cambiados")
    va = antes.vectores[antes.gold.orden.index(ident)]
    vb = despues.vectores[despues.gold.orden.index(ident)]
    if not np.array_equal(va, vb):
        marcas.append("vector cambiado")
    return marcas or ["igual"]


def _detalle_cambios(
    casos: Sequence[Caso],
    antes: Paquete,
    despues: Paquete,
    recs: dict[str, dict[str, Recuperacion]],
    valores: dict[str, dict[str, dict[str, float]]],
    preguntas: dict[str, str],
    vectores: dict[str, list[float]],
    corte: str,
    viejos: set[str],
) -> list[dict[str, Any]]:
    """Casos en los que cambia alguna métrica, con lo necesario para explicarlo."""
    filas: list[dict[str, Any]] = []
    for caso in casos:
        a, b = valores[antes.nombre][caso.id], valores[despues.nombre][caso.id]
        if a == b:
            continue
        lados: dict[str, Any] = {}
        for rotulo, paquete in (("antes", antes), ("despues", despues)):
            r = recs[paquete.nombre][caso.id]
            lados[rotulo] = {
                "medidas": valores[paquete.nombre][caso.id],
                "rango_esperado": rangos(
                    paquete, preguntas[caso.id], vectores, corte, caso.esperados
                ),
                "sin_recuperacion": r.sin_recuperacion,
                "top4": [
                    {
                        "chunk_id": i,
                        "documento": cr.titulo(paquete.gold.docs[i]),
                        "esperado": cr.titulo(paquete.gold.docs[i]) in caso.esperados,
                        "puesto_bm25": r.bm25.index(i) + 1 if i in r.bm25 else None,
                        "puesto_vector": r.vector.index(i) + 1 if i in r.vector else None,
                        "cambios": etiquetas(antes, despues, i, viejos),
                    }
                    for i in r.top
                ],
            }
        filas.append({"id": caso.id, "clase": caso.clase, "parte": caso.parte, **lados})
    return filas


# --------------------------------------------------------------------------
# Informe
# --------------------------------------------------------------------------


def _celda(m: dict[str, Any], n: int, metrica: str) -> str:
    valor = f"{m['media']:.3f}" if metrica.startswith("mrr") else f"{int(m['suma'])}/{n}"
    return f"{valor} [{m['ic95'][0]:.3f}; {m['ic95'][1]:.3f}]"


def tablas_markdown(resultado: dict[str, Any]) -> str:
    lineas = [
        "# Tablas generadas desde resultados.json",
        "",
    ]
    if not resultado["paridad"]["estricta"]:
        lineas += [
            "**Sin paridad estricta** con las listas archivadas (ver paridad.json): "
            f"{resultado['paridad']['listas_iguales']}.",
            "",
        ]
    lineas += [
        "## Medias por variante (IC95 bootstrap)",
        "",
        "| Grupo | Variante | Acierto top 4 | Acierto candidatos | MRR top 4 |",
        "|---|---|---|---|---|",
    ]
    variantes = resultado["variantes"]
    for grupo in variantes[0]["resumen"]:
        for v in variantes:
            g = v["resumen"][grupo]
            celdas = " | ".join(_celda(g[m], g["n"], m) for m in METRICAS)
            lineas.append(f"| {grupo} | {v['nombre']} | {celdas} |")
    lineas += [
        "",
        "## Diferencias pareadas (después − antes)",
        "",
        "| Comparación | Grupo | Métrica | n | Diferencia | IC95 | Ganan | Pierden | p signos |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for comp in resultado["comparaciones"]:
        for grupo, g in comp["grupos"].items():
            for metrica in METRICAS:
                m = g[metrica]
                lineas.append(
                    f"| {comp['antes']} → {comp['despues']} | {grupo} | {metrica} | {g['n']} | "
                    f"{m['diferencia']:+.3f} | [{m['ic95'][0]:+.3f}; {m['ic95'][1]:+.3f}] | "
                    f"{len(m['ganan'])} | {len(m['pierden'])} | {m['p_signo']:.3f} |"
                )
    lineas += [
        "",
        "## Fragmentos históricos (derogados o sustituidos) en el top 4",
        "",
        "| Conjunto | Variante | Preguntas | Preguntas con histórico | Fragmentos en top 4 |",
        "|---|---|---|---|---|",
    ]
    for conjunto, filas in resultado["historicos"]["conteos"].items():
        for nombre, c in filas.items():
            lineas.append(
                f"| {conjunto} | {nombre} | {c['preguntas']} | {c['preguntas_con_historico']} | "
                f"{c['fragmentos_historicos_en_top4']} |"
            )
    return "\n".join(lineas) + "\n"


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------


def _json(ruta: Path, datos: Any) -> None:
    ruta.write_text(json.dumps(datos, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def _entorno() -> dict[str, Any]:
    commit = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=cr.RAIZ_REPO, capture_output=True, text=True
    ).stdout.strip()
    sucio = subprocess.run(
        ["git", "status", "--porcelain"], cwd=cr.RAIZ_REPO, capture_output=True, text=True
    ).stdout.strip()
    return {
        "fecha": datetime.now().astimezone().isoformat(timespec="seconds"),
        "commit": commit,
        "arbol_con_cambios": bool(sucio),
        "python": sys.version.split()[0],
        **{p: importlib.metadata.version(p) for p in ("numpy", "rank-bm25", "chromadb")},
    }


def _ejecutar(args: argparse.Namespace) -> int:
    paquetes: list[Paquete] = []
    for nombre in args.paquete or PAQUETES_POR_DEFECTO:
        ruta = Path(nombre) if Path(nombre).is_dir() else cr.RELEASES / nombre
        paquetes.append(cargar_paquete(ruta))
        print(f"{paquetes[-1].nombre}: {len(paquetes[-1].gold.orden)} registros, huellas correctas")
    digests = {p.manifiesto["embedding"]["model_digest"] for p in paquetes}
    if len(digests) != 1:
        raise ErrorComparacion("Los paquetes declaran modelos de embeddings distintos")
    cortes = {args.fecha_corte} if args.fecha_corte else set()
    cortes = cortes or {
        p.manifiesto["vigencia_fecha_corte"]
        for p in paquetes
        if "vigencia_fecha_corte" in p.manifiesto
    }
    if len(cortes) != 1:
        raise ErrorComparacion("Indica una única --fecha-corte")
    corte = cortes.pop()

    referencia = cr.cargar_referencia(args.referencia)
    base = next((p for p in paquetes if p.nombre == referencia["gold"]["paquete"]), None)
    if base is None:
        raise ErrorComparacion(
            f"Falta el paquete de la referencia: {referencia['gold']['paquete']}"
        )
    if referencia["perfil"]["k_candidates"] != perfil_produccion().k_candidates:
        raise ErrorComparacion("k_candidates de la referencia no es el de producción")

    banco = {c["id"]: c["pregunta"] for c in load_ground_truth_v02()}
    reales = preguntas_reales(args.preguntas_reales)
    preguntas = {**banco, **reales}
    casos = [
        Caso(
            c["id"],
            c["clase"],
            c["parte"],
            frozenset(cr._nfc(d) for d in c["documentos_esperados"]),
        )
        for c in referencia["casos"]
    ]
    split = None
    if args.split:
        datos = json.loads(args.split.read_text(encoding="utf-8"))
        split = {
            "archivo": str(args.split),
            "hash": datos["hash"],
            "hash_igual_a_referencia": datos["hash"] == referencia["split"]["hash"],
            "dev_igual": sorted(datos["dev"]) == sorted(c.id for c in casos if c.parte == "dev"),
            "test_igual": sorted(datos["test"]) == sorted(c.id for c in casos if c.parte == "test"),
        }

    vectores = vectores_de_consulta(
        [consulta_de(q) for q in preguntas.values()], cache=args.cache, digest=digests.pop()
    )
    cache = json.loads(args.cache.read_text(encoding="utf-8"))

    args.salida.mkdir(parents=True, exist_ok=True)
    recs = {base.nombre: recuperar(base, preguntas, vectores, corte)}
    control = cr.control_bm25(referencia, base.gold, banco)
    informe_paridad = informe_de_paridad(
        referencia, base, recs[base.nombre], preguntas, vectores, corte, control, args.captura
    )
    informe_paridad.update(referencia=args.referencia.name, entorno=_entorno())
    _json(args.salida / "paridad.json", informe_paridad)
    for origen, conteo in informe_paridad["listas_iguales"].items():
        print(f"Paridad ({origen}): {conteo} de {len(casos)} casos")
    captura = informe_paridad["control_captura"]
    if not puede_comparar(
        informe_paridad["paridad"],
        captura["top4_y_bm25_identicos"] if captura else None,
        args.continuar_sin_paridad,
    ):
        print("Sin paridad: no se comparan paquetes. Ver paridad.json", file=sys.stderr)
        return 1

    variantes: list[Paquete] = []
    for p in paquetes:
        if p.controlado:
            variantes.append(sin_filtro(p))
        variantes.append(p)
    for v in variantes:
        if v.nombre not in recs:
            recs[v.nombre] = recuperar(v, preguntas, vectores, corte)
    valores = {v.nombre: medidas(v, casos, recs[v.nombre]) for v in variantes}

    viejos = set().union(*(historicos(p, corte) for p in paquetes))
    textos_viejos = {p.gold.docs[i].page_content for p in paquetes for i in historicos(p, corte)}
    conjuntos = {
        "banco (66)": list(banco),
        "banco con documento esperado (58)": [c.id for c in casos],
        "preguntas reales, por turno": list(reales),
    }
    conteos: dict[str, dict[str, Any]] = {}
    copias: dict[str, list[str]] = {}
    for v in variantes:
        iguales = {
            i for i, d in v.gold.docs.items() if d.page_content in textos_viejos and i not in viejos
        }
        copias[v.nombre] = sorted(iguales)
        for conjunto, ids in conjuntos.items():
            conteos.setdefault(conjunto, {})[v.nombre] = contar_historicos(
                {q: recs[v.nombre][q] for q in ids}, viejos | iguales
            )

    nombres = [v.nombre for v in variantes]
    comparaciones = [
        {
            "antes": a,
            "despues": b,
            "grupos": comparar_medidas(
                casos, valores[a], valores[b], args.semilla, args.repeticiones
            ),
        }
        for n, a in enumerate(nombres)
        for b in nombres[n + 1 :]
    ]
    por_nombre = {v.nombre: v for v in variantes}
    pares = [(a.nombre, b.nombre) for a, b in zip(variantes, variantes[1:], strict=False)]
    pares += [
        (a.nombre, b.nombre)
        for a, b in zip(paquetes, paquetes[1:], strict=False)
        if (a.nombre, b.nombre) not in pares
    ]
    cambios = [
        {
            "antes": a,
            "despues": b,
            "casos": _detalle_cambios(
                casos,
                por_nombre[a],
                por_nombre[b],
                recs,
                valores,
                preguntas,
                vectores,
                corte,
                viejos,
            ),
        }
        for a, b in pares
    ]

    hnsw: dict[str, Any] | None = None
    if args.control_hnsw:
        hnsw = {}
        for v in variantes:
            aproximado = recuperar(v, preguntas, vectores, corte, carril_hnsw(v))
            m = medidas(v, casos, aproximado)
            hnsw[v.nombre] = {
                "preguntas": len(preguntas),
                "lista_vectorial_distinta": [
                    q for q in preguntas if aproximado[q].vector != recs[v.nombre][q].vector
                ],
                "top4_distinto": [
                    q for q in preguntas if aproximado[q].top != recs[v.nombre][q].top
                ],
                "sumas": {x: sum(m[c.id][x] for c in casos) for x in METRICAS},
            }

    sensibilidad: dict[str, Any] | None = None
    if args.cache_alternativa:
        de_casos = {c.id: preguntas[c.id] for c in casos}
        otros, dispositivo = leer_vectores(
            args.cache_alternativa, [consulta_de(q) for q in de_casos.values()]
        )
        alternos = {v.nombre: recuperar(v, de_casos, otros, corte) for v in variantes}
        medidos = {v.nombre: medidas(v, casos, alternos[v.nombre]) for v in variantes}
        sensibilidad = {
            "cache": str(args.cache_alternativa),
            "sha256": _sha256(args.cache_alternativa),
            "dispositivo": dispositivo,
            "variantes": {
                v: {
                    "sumas": {x: sum(m[c.id][x] for c in casos) for x in METRICAS},
                    "top4_distinto": [
                        c.id for c in casos if alternos[v][c.id].top != recs[v][c.id].top
                    ],
                    "casos_con_otro_resultado": [
                        c.id for c in casos if m[c.id] != valores[v][c.id]
                    ],
                }
                for v, m in medidos.items()
            },
            "comparaciones": [
                {
                    "antes": a,
                    "despues": b,
                    "grupos": comparar_medidas(
                        casos, medidos[a], medidos[b], args.semilla, args.repeticiones
                    ),
                }
                for n, a in enumerate(nombres)
                for b in nombres[n + 1 :]
            ],
        }

    perfil = perfil_produccion()
    resultado = {
        "entorno": _entorno(),
        "perfil": dataclasses.asdict(perfil),
        "fecha_corte": corte,
        "carril_vectorial": "coseno exacto sobre los vectores del paquete (no HNSW)",
        "bootstrap": {"semilla": args.semilla, "repeticiones": args.repeticiones},
        "vectores_consulta": {
            "cache": str(args.cache),
            "sha256": _sha256(args.cache),
            **{k: cache[k] for k in ("modelo", "digest", "ollama_version", "contrato")},
            "dispositivo": cache.get("dispositivo", "sin registrar"),
        },
        "paridad": {
            "estricta": informe_paridad["paridad"],
            "listas_iguales": informe_paridad["listas_iguales"],
        },
        "sensibilidad": sensibilidad,
        "paquetes": {
            p.nombre: {
                "registros": len(p.gold.orden),
                "huella_ids_textos_metadatos": p.gold.huella,
                "sha256_payload": p.manifiesto["files"]["GOLD_A.jsonl.gz"]["sha256"],
            }
            for p in paquetes
        },
        "split": split,
        "casos": [{**dataclasses.asdict(c), "esperados": sorted(c.esperados)} for c in casos],
        "variantes": [
            {
                "nombre": v.nombre,
                "ablacion": v.nombre.endswith("-sin-filtro"),
                "resumen": resumen(casos, valores[v.nombre], args.semilla, args.repeticiones),
                "medidas": valores[v.nombre],
                "sin_recuperacion": {
                    q: r.sin_recuperacion for q, r in recs[v.nombre].items() if r.sin_recuperacion
                },
                "recuperado": {q: dataclasses.asdict(r) for q, r in recs[v.nombre].items()},
            }
            for v in variantes
        ],
        "comparaciones": comparaciones,
        "cambios": cambios,
        "historicos": {
            "ids": sorted(viejos),
            "estados": {
                i: str(p.gold.docs[i].metadata.get("vigencia_estado"))
                for p in paquetes
                for i in historicos(p, corte)
            },
            "mismo_texto_con_otro_id": copias,
            "conteos": conteos,
        },
        "control_hnsw": hnsw,
    }
    _json(args.salida / "resultados.json", resultado)
    (args.salida / "tablas.md").write_text(tablas_markdown(resultado), encoding="utf-8")
    for v in variantes:
        total = resumen(casos, valores[v.nombre], args.semilla, args.repeticiones)["total"]
        print(
            f"  {v.nombre}: top4 {int(total['acierto_top4']['suma'])}/{total['n']}, "
            f"candidatos {int(total['acierto_candidatos']['suma'])}/{total['n']}, "
            f"MRR {total['mrr_top4']['media']:.3f}"
        )
    print(f"Resultados en {args.salida}")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument(
        "--paquete",
        action="append",
        help="Nombre en data/chroma-releases o ruta; repetible, en orden cronológico",
    )
    parser.add_argument("--salida", type=Path, required=True, help="Carpeta para los JSON")
    parser.add_argument("--cache", type=Path, default=CACHE_POR_DEFECTO)
    parser.add_argument("--fecha-corte", help="AAAA-MM-DD (por defecto, la del manifiesto)")
    parser.add_argument("--referencia", type=Path, default=cr.REFERENCIA_POR_DEFECTO)
    parser.add_argument("--preguntas-reales", type=Path, default=PREGUNTAS_REALES)
    parser.add_argument("--split", type=Path, help="Split externo para cotejar dev/test")
    parser.add_argument("--control-hnsw", action="store_true")
    parser.add_argument(
        "--captura",
        help="http://host:puerto/colección con una COPIA de la colección de las listas archivadas",
    )
    parser.add_argument(
        "--continuar-sin-paridad",
        action="store_true",
        help="Comparar aunque difiera una lista vectorial, si la captura reproduce top 4 y BM25",
    )
    parser.add_argument(
        "--cache-alternativa",
        type=Path,
        help="Otros vectores de consulta ya calculados, para medir la sensibilidad",
    )
    parser.add_argument("--semilla", type=int, default=SEMILLA)
    parser.add_argument("--repeticiones", type=int, default=REPETICIONES)
    args = parser.parse_args(argv)
    try:
        return _ejecutar(args)
    except (ErrorComparacion, cr.ErrorReferencia) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
