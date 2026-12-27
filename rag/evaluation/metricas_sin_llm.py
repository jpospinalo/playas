"""Métricas fijas sin LLM sobre ``legal-ground-truth-v0.2``: cero tokens y
resultado determinista.

Son las métricas que se corren **siempre** que se cambie la ingesta, el
retriever o los prompts, antes de gastar en el juez RAGAS:

Recuperación con la pregunta original (corre el retriever híbrido de
producción; requiere ChromaDB y Ollama de embeddings, sin modelo generador):

- ``acierto_doc_4``: el documento esperado está entre los 4 fragmentos que
  **llegan al modelo** (no en el top-4 de un ranking más largo).
- ``acierto_doc_20`` y ``mrr_doc_20``: presencia e inverso de la posición del
  documento esperado en el top-20.
- ``doc_recall_4``: fracción de los documentos esperados (hay casos con dos)
  presentes en los 4 fragmentos.
- ``articulos_4``: fracción de las referencias precisas que cita el equipo
  jurídico (artículos con numeración jerárquica como ``5.3.6.2`` y normas con
  número y año, en la respuesta y en ``ubicacion_evidencia``) que aparecen en
  el texto de esos 4 fragmentos. Mide si llega el artículo exacto, no solo el
  documento.
- ``docs_distintos_4``: documentos distintos entre los 4 fragmentos.
- ``fuga_territorial_4``: llega una norma local de un lugar que la pregunta
  no menciona (p. ej. el reglamento de Cartagena ante una pregunta general).

Recuperación por la ruta real de producción (sufijo ``_multi``):

El grafo no recupera con la pregunta cruda: recupera con la pregunta original
y con la consulta enriquecida por separado y fusiona las listas (ver
``agent._compose_retrieval_query``). Medir solo la pregunta cruda deja
fuera ese efecto, así que ``acierto_doc_4_multi``, ``mrr_doc_20_multi`` y
``articulos_4_multi`` repiten las tres métricas centrales por esa ruta,
reusando la ``enriched_query`` que la caché de generación ya guardó —sin
ningún LLM—. Las métricas sin sufijo se conservan tal cual, con la pregunta
cruda, para que la línea base versionada siga siendo comparable. Valen
``None`` en los casos donde la caché no trae consulta enriquecida.

Grafo completo (sobre una caché de ``generation_cache.py`` ya generada; no
genera nada):

- ``acierto_doc_4_grafo`` y ``articulos_4_grafo``: lo mismo que arriba, pero
  con los fragmentos que recuperó el grafo con la consulta enriquecida.
- ``citas_validas``: el validador de producción acepta las citas ``[docN]``.
- ``respuestas_con_refs_sin_respaldo``: la respuesta cita normas o artículos
  que no están en ningún fragmento ni en la pregunta.
- ``refs_esperadas_en_respuesta``: fracción de las referencias del equipo
  jurídico que la respuesta menciona.
- ``fuga_plantilla``: la respuesta imprime texto de instrucción del prompt en
  vez de contenido jurídico (``[docN]`` literal, o el arranque de la
  descripción de una sección de ``AGENT_RESPONSE_SECTIONS``). Las frases no se
  copian aquí: se derivan de ese diccionario, así que la métrica no puede
  quedar desincronizada del prompt.

Cada métrica global lleva un intervalo de confianza del 95 % por bootstrap con
semilla fija, y el reporte se desglosa por tipo de pregunta, revisión y clase
de documento esperado. Si existe la línea base versionada
(``data/linea-base-sin-llm-v0.2.json``), se compara contra ella: una métrica
es regresión si sale del intervalo de la línea base en la dirección mala.

Uso:
    CHROMA_HOST=… OLLAMA_BASE_URL=… uv run python -m evaluation.metricas_sin_llm
    uv run python -m evaluation.metricas_sin_llm --sin-recuperacion   # solo la caché
    uv run python -m evaluation.metricas_sin_llm --guardar-linea-base
"""

from __future__ import annotations

import argparse
import asyncio
import json
import random
import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import lru_cache
from itertools import dropwhile
from pathlib import Path
from typing import Any

from evaluation.generation_cache import CACHE_PATH, load_cache
from evaluation.ground_truth_v02 import load_ground_truth_v02
from evaluation.ragas_common import git_state
from evaluation.retrieval_baseline import (
    DEEP_K,
    PROD_K,
    PROD_K_CANDIDATES,
    doc_recall_at_k,
    first_relevant_rank,
)
from evaluation.run_paths import tagged
from evaluation.territorio import LUGARES, lugar_de_norma
from rag.core import prompts as _prompts
from rag.core.agent import _validate_citations

# Secciones guiadas del prompt con que se generó la línea base (caché de
# generación). Se congelan aquí para seguir detectando esas fugas en las
# respuestas ya guardadas; si el prompt vigente define otras, se usan esas.
_SECCIONES_LINEA_BASE: dict[str, str] = {
    "Criterio principal": "la regla jurídica central, en dos a cuatro oraciones",
    "Desarrollo jurídico": (
        "el razonamiento de la Sala, los hechos procesales relevantes, las normas "
        "aplicadas y las condiciones de aplicabilidad"
    ),
    "Síntesis jurisprudencial": (
        "convergencias, divergencias o evolución del criterio entre las fuentes; "
        "se omite cuando hay un solo documento"
    ),
    "Límites de evidencia": ("qué aspectos no cubre el contexto y qué completaría la respuesta"),
}
AGENT_RESPONSE_SECTIONS: dict[str, str] = getattr(
    _prompts, "AGENT_RESPONSE_SECTIONS", _SECCIONES_LINEA_BASE
)

REPORT_PATH = Path("evaluation/results/metricas-sin-llm-v0.2.json")
BASELINE_PATH = Path("evaluation/data/linea-base-sin-llm-v0.2.json")

SEMILLA = 20261028
REPETICIONES = 2000

_NORMA_RE = re.compile(
    r"\b(ley|decreto|resolucion|acuerdo)(?:[\s-]+ley)?\s+(?:no\.?\s*)?(\d{1,5})\s+de\s+(\d{4})"
)
# Solo numeración jerárquica (≥ 3 niveles): "artículo 15" es ambiguo entre normas.
_ARTICULO_RE = re.compile(r"\b\d+\.\d+\.\d+(?:\.\d+)*\b")


@dataclass(frozen=True)
class Metrica:
    clave: str
    seccion: str  # "recuperacion" o "respuesta"
    sentido: int  # 1: más alto es mejor; -1: más bajo es mejor; 0: informativa


METRICAS: tuple[Metrica, ...] = (
    Metrica("acierto_doc_4", "recuperacion", 1),
    Metrica("acierto_doc_20", "recuperacion", 1),
    Metrica("mrr_doc_20", "recuperacion", 1),
    Metrica("doc_recall_4", "recuperacion", 1),
    Metrica("articulos_4", "recuperacion", 1),
    Metrica("docs_distintos_4", "recuperacion", 0),
    Metrica("fuga_territorial_4", "recuperacion", -1),
    Metrica("acierto_doc_4_multi", "recuperacion", 1),
    Metrica("mrr_doc_20_multi", "recuperacion", 1),
    Metrica("articulos_4_multi", "recuperacion", 1),
    Metrica("acierto_doc_4_grafo", "respuesta", 1),
    Metrica("articulos_4_grafo", "respuesta", 1),
    Metrica("citas_validas", "respuesta", 1),
    Metrica("respuestas_con_refs_sin_respaldo", "respuesta", -1),
    Metrica("refs_esperadas_en_respuesta", "respuesta", 1),
    Metrica("fuga_plantilla", "respuesta", -1),
)
SENTIDO = {m.clave: m.sentido for m in METRICAS}

# Métricas de la ruta de producción. Están siempre presentes en cada fila —con
# valor ``None`` si no hubo consulta enriquecida— para que el reporte no
# dependa de qué caso quedó primero.
CLAVES_MULTI = ("acierto_doc_4_multi", "mrr_doc_20_multi", "articulos_4_multi")

# Métricas que se desglosan por grupo en el reporte Markdown.
DESGLOSE = (
    "acierto_doc_4",
    "acierto_doc_4_multi",
    "mrr_doc_20",
    "articulos_4",
    "fuga_territorial_4",
    "acierto_doc_4_grafo",
    "respuestas_con_refs_sin_respaldo",
)
GRUPOS = ("tipo", "revisado", "clase_esperada")


def _plano(texto: str) -> str:
    """Minúsculas y sin tildes, para comparar sin depender de la escritura."""
    descompuesto = unicodedata.normalize("NFD", texto.lower())
    return "".join(c for c in descompuesto if unicodedata.category(c) != "Mn")


def referencias_legales(texto: str) -> set[str]:
    """Normas con número y año (``ley 768/2002``) y artículos jerárquicos
    (``art 5.3.6.2``) citados en ``texto``."""
    plano = _plano(texto)
    refs = {f"{tipo} {numero}/{anio}" for tipo, numero, anio in _NORMA_RE.findall(plano)}
    refs |= {f"art {a}" for a in _ARTICULO_RE.findall(plano)}
    return refs


def norma_local(fragmento: dict[str, Any]) -> str | None:
    """Lugar de una norma local, o ``None`` si no es normativa local."""
    return lugar_de_norma(fragmento)


GOLD_DIR = Path(__file__).resolve().parents[2] / "data" / "documents" / "gold"


@lru_cache(maxsize=1)
def tipos_del_corpus(gold_dir: Path = GOLD_DIR) -> dict[str, str]:
    """Título (NFC) → ``doc_type`` de cada documento de la capa gold.

    Se lee del corpus versionado (primer fragmento de cada ``.jsonl``), así
    que un documento nuevo o un cambio de tipo en una actualización del
    corpus se refleja sin tocar este módulo. Sin capa gold, devuelve ``{}``.
    """
    tipos: dict[str, str] = {}
    for path in sorted(gold_dir.glob("*/*.jsonl")):
        with path.open(encoding="utf-8") as stream:
            primera = stream.readline()
        if not primera.strip():
            continue
        meta = json.loads(primera).get("metadata") or {}
        titulo = unicodedata.normalize("NFC", str(meta.get("title", "")))
        tipos[titulo] = str(meta.get("doc_type") or path.parent.name)
    return tipos


def clase_esperada(documentos: list[str]) -> str:
    """Clase de los documentos esperados según su ``doc_type`` en el corpus.

    Si un título no está en la capa gold se usa la convención de nombres:
    las sentencias se titulan ``AP <demandante> VS <demandado>``. (Esa sola
    regla clasificaba como normativa la sentencia de segunda instancia,
    cuyo título no empieza por «AP».)
    """
    if not documentos:
        return "sin documento"
    tipos = tipos_del_corpus()
    clases = {
        tipos.get(unicodedata.normalize("NFC", d))
        or ("jurisprudencia" if d.startswith("AP ") else "normativa")
        for d in documentos
    }
    return clases.pop() if len(clases) == 1 else "mixta"


# Palabras sin contenido que no sirven para reconocer una frase de instrucción.
_VACIAS = frozenset(
    (
        "el",
        "la",
        "los",
        "las",
        "de",
        "del",
        "en",
        "y",
        "o",
        "que",
        "un",
        "una",
        "se",
        "su",
        "a",
        "con",
    )
)


def _frase_instruccion(descripcion: str) -> str:
    """Patrón de las tres primeras palabras con contenido de ``descripcion``.

    Se descartan las palabras vacías iniciales —el modelo copia la descripción
    sin el artículo— y se conservan las intermedias para exigir que la frase
    sea contigua. Tres palabras bastan para distinguir el texto de instrucción
    de la prosa jurídica normal, y no tanto como para fallar ante un recorte.
    """
    palabras = list(dropwhile(lambda p: p in _VACIAS, re.findall(r"[a-z]+", _plano(descripcion))))
    frase: list[str] = []
    con_contenido = 0
    for palabra in palabras:
        frase.append(palabra)
        if palabra not in _VACIAS:
            con_contenido += 1
        if con_contenido == 3:
            break
    return r"\s+".join(frase)


_FUGAS = tuple(
    re.compile(patron)
    for patron in (
        r"\[docn\]",
        *(_frase_instruccion(d) for d in AGENT_RESPONSE_SECTIONS.values()),
    )
)


def fuga_de_plantilla(respuesta: str) -> bool:
    """``True`` si la respuesta imprime texto de instrucción del prompt.

    En la línea base del corpus congelado pasaba en 10 de 66 respuestas: el
    modelo copiaba la descripción de la sección junto al título (p. ej.
    "Criterio principal — regla jurídica central en 2–4 oraciones con [docN]")
    porque en el prompt el título y su descripción compartían línea.
    """
    plano = _plano(respuesta)
    return any(patron.search(plano) for patron in _FUGAS)


def _cobertura(esperadas: set[str], encontradas: set[str]) -> float | None:
    return len(esperadas & encontradas) / len(esperadas) if esperadas else None


def _refs_esperadas(caso: dict[str, Any]) -> set[str]:
    return referencias_legales(f"{caso['respuesta']} {caso['ubicacion_evidencia']}")


def _grupos(caso: dict[str, Any]) -> dict[str, Any]:
    return {
        "case_id": caso["id"],
        "tipo": caso["tipo"],
        "revisado": str(caso.get("revisado")),
        "clase_esperada": clase_esperada(caso["documentos_esperados"]),
    }


def metricas_recuperacion(
    caso: dict[str, Any], top4: list[dict[str, Any]], titulos_20: list[str]
) -> dict[str, Any]:
    """Métricas de un caso. ``top4``: fragmentos que llegan al modelo, con
    ``title``, ``doc_type`` y ``texto``; ``titulos_20``: títulos del top-20.
    Las métricas que no aplican al caso valen ``None``."""
    esperados = caso["documentos_esperados"]
    titulos_4 = [f["title"] for f in top4]
    pregunta = _plano(caso["pregunta"])
    lugares = {lugar for f in top4 if (lugar := norma_local(f)) is not None}
    posicion = first_relevant_rank(titulos_20, esperados) if esperados else None
    return {
        **_grupos(caso),
        "titulos_4": titulos_4,
        "lugares_4": sorted(lugares),
        "acierto_doc_4": first_relevant_rank(titulos_4, esperados) is not None
        if esperados
        else None,
        "acierto_doc_20": posicion is not None if esperados else None,
        "posicion_doc_20": posicion,
        "mrr_doc_20": (1 / posicion if posicion else 0.0) if esperados else None,
        "doc_recall_4": doc_recall_at_k(titulos_4, esperados, len(titulos_4))
        if esperados
        else None,
        "articulos_4": _cobertura(
            _refs_esperadas(caso), referencias_legales(" ".join(f["texto"] for f in top4))
        ),
        "docs_distintos_4": len(set(titulos_4)),
        "fuga_territorial_4": any(
            not any(p in pregunta for p in LUGARES[lugar]) for lugar in lugares
        ),
    }


def metricas_multiconsulta(
    caso: dict[str, Any], top4: list[dict[str, Any]], titulos_20: list[str]
) -> dict[str, Any]:
    """Las tres métricas centrales de recuperación, pero por la ruta que corre
    en producción: la pregunta original y la consulta enriquecida recuperadas
    por separado y fusionadas. Las claves llevan sufijo ``_multi`` para no
    pisar las de la pregunta cruda, que son las que compara la línea base."""
    esperados = caso["documentos_esperados"]
    titulos_4 = [f["title"] for f in top4]
    posicion = first_relevant_rank(titulos_20, esperados) if esperados else None
    return {
        "acierto_doc_4_multi": first_relevant_rank(titulos_4, esperados) is not None
        if esperados
        else None,
        "mrr_doc_20_multi": (1 / posicion if posicion else 0.0) if esperados else None,
        "articulos_4_multi": _cobertura(
            _refs_esperadas(caso), referencias_legales(" ".join(f["texto"] for f in top4))
        ),
    }


def metricas_respuesta(
    caso: dict[str, Any],
    answer: str,
    contexts: list[str],
    context_titles: list[str] | None = None,
    context_block: str | None = None,
) -> dict[str, Any]:
    """Métricas de una respuesta ya generada, contra sus propios fragmentos.

    ``context_block`` es el texto exacto que recibió el modelo (fragmentos más
    las líneas de metadatos «Norma:», «Artículo:», «Radicado:»). Si está, el
    respaldo se mide contra él: citar el artículo que el modelo vio en los
    metadatos no es inventarlo. Las cachés antiguas no lo guardan y se miden
    solo contra los fragmentos.
    """
    citadas = referencias_legales(answer)
    respaldo = (
        referencias_legales(" ".join(contexts))
        | referencias_legales(context_block or "")
        | referencias_legales(caso["pregunta"])
    )
    sin_respaldo = sorted(citadas - respaldo)
    esperados = caso["documentos_esperados"]
    return {
        **_grupos(caso),
        "acierto_doc_4_grafo": first_relevant_rank(context_titles, esperados) is not None
        if esperados and context_titles is not None
        else None,
        "articulos_4_grafo": _cobertura(
            _refs_esperadas(caso), referencias_legales(" ".join(contexts))
        ),
        "citas_validas": _validate_citations(answer, len(contexts)),
        "refs_sin_respaldo": sin_respaldo,
        # Por caso: la respuesta tiene al menos una referencia sin respaldo.
        "respuestas_con_refs_sin_respaldo": bool(sin_respaldo),
        "refs_esperadas_en_respuesta": _cobertura(_refs_esperadas(caso), citadas),
        "fuga_plantilla": fuga_de_plantilla(answer),
    }


def intervalo_95(valores: list[float]) -> list[float] | None:
    """Intervalo de confianza del 95 % de la media por bootstrap percentil,
    con semilla fija para que sea reproducible."""
    if len(valores) < 2:
        return None
    rng = random.Random(SEMILLA)
    n = len(valores)
    medias = sorted(sum(rng.choices(valores, k=n)) / n for _ in range(REPETICIONES))
    return [medias[int(0.025 * REPETICIONES)], medias[int(0.975 * REPETICIONES) - 1]]


def _valores(filas: Iterable[dict[str, Any]], clave: str) -> list[float]:
    return [float(f[clave]) for f in filas if f.get(clave) is not None]


def resumir(filas: list[dict[str, Any]], con_intervalo: bool = True) -> dict[str, dict[str, Any]]:
    """Media, ``n`` y (opcional) intervalo del 95 % de cada métrica presente,
    ignorando los casos donde no aplica (``None``)."""
    resumen: dict[str, dict[str, Any]] = {}
    for m in METRICAS:
        # Se mira cada fila, no solo la primera: una métrica que no aplica a
        # todos los casos (p. ej. las de la ruta de producción cuando la caché
        # no trae consulta enriquecida) desaparecería del reporte según qué
        # caso quedara primero.
        if not any(m.clave in f for f in filas):
            continue
        valores = _valores(filas, m.clave)
        resumen[m.clave] = {
            "n": len(valores),
            "valor": sum(valores) / len(valores) if valores else None,
        }
        if con_intervalo:
            resumen[m.clave]["ic95"] = intervalo_95(valores)
    return resumen


def resumir_por(filas: list[dict[str, Any]], campo: str) -> dict[str, dict[str, dict[str, Any]]]:
    """``resumir`` (sin intervalo) por cada valor de ``campo``."""
    grupos = sorted({str(f[campo]) for f in filas})
    return {
        g: resumir([f for f in filas if str(f[campo]) == g], con_intervalo=False) for g in grupos
    }


def comparar(
    actual: dict[str, dict[str, Any]],
    filas_actuales: list[dict[str, Any]],
    base: dict[str, Any],
) -> dict[str, dict[str, Any]]:
    """Compara contra la línea base, métrica por métrica.

    ``casos_peor`` y ``casos_mejor`` son los casos cuyo valor cambió. Los casos
    que la línea base marca como ``inestables`` para esa métrica (cambian
    entre reinicios de ChromaDB por la búsqueda aproximada HNSW, sin que
    cambie el sistema) van aparte, en ``casos_inestables``, y no cuentan.

    ``estado``:

    - ``igual``: ningún caso estable cambió, o los cambios se compensan.
    - ``regresion`` / ``mejora``: el valor sale del IC 95 % de la línea base
      en esa dirección.
    - ``peor_en_margen`` / ``mejor_en_margen``: cambió dentro del intervalo.
      Es un cambio real (todo es determinista), pero no se puede afirmar que
      generalice más allá de estos casos.
    """
    por_caso = {f["case_id"]: f for f in filas_actuales}
    inestables = base.get("inestables", {})
    resultado: dict[str, dict[str, Any]] = {}
    for clave, b in base["global"].items():
        a = actual.get(clave)
        if a is None or a["valor"] is None or b["valor"] is None:
            continue
        sentido = SENTIDO.get(clave, 0)
        peor, mejor, ruido = [], [], []
        for case_id, vb in base.get("casos", {}).get(clave, {}).items():
            va = por_caso.get(case_id, {}).get(clave)
            if va is None or vb is None or float(va) == vb:
                continue
            if case_id in inestables.get(clave, ()):
                ruido.append(case_id)
            elif sentido * (float(va) - vb) < 0:
                peor.append(case_id)
            elif sentido * (float(va) - vb) > 0:
                mejor.append(case_id)
        delta = a["valor"] - b["valor"]
        estado = "igual"
        # Sin valores por caso en la línea base, se decide solo por el global.
        cambio = bool(peor or mejor) if clave in base.get("casos", {}) else True
        if sentido and cambio and delta:
            empeora = sentido * delta < 0
            estado = "peor_en_margen" if empeora else "mejor_en_margen"
            if b.get("ic95") and not b["ic95"][0] <= a["valor"] <= b["ic95"][1]:
                estado = "regresion" if empeora else "mejora"
        resultado[clave] = {
            "base": b["valor"],
            "actual": a["valor"],
            "delta": delta,
            "estado": estado,
            "casos_peor": sorted(peor),
            "casos_mejor": sorted(mejor),
            "casos_inestables": sorted(ruido),
        }
    return resultado


def linea_base(
    reporte: dict[str, Any], inestables: dict[str, list[str]] | None = None
) -> dict[str, Any]:
    """Resumen global y valores por caso de un reporte, para versionar.
    ``inestables``: casos por métrica que cambian entre reinicios de ChromaDB
    (medidos aparte; se conservan al guardar una nueva línea base)."""
    global_: dict[str, Any] = {}
    casos: dict[str, dict[str, float | None]] = {}
    for seccion in ("recuperacion", "respuesta"):
        datos = reporte.get(seccion)
        if not datos:
            continue
        global_.update(datos["global"])
        for clave in datos["global"]:
            casos[clave] = {
                f["case_id"]: None if f.get(clave) is None else float(f[clave])
                for f in datos["casos"]
            }
    return {
        "dataset": reporte["dataset"],
        "fecha": reporte["fecha"],
        "git": reporte["git"],
        "cache": reporte.get("respuesta", {}).get("cache"),
        "corpus": reporte.get("corpus"),
        "inestables": inestables or {},
        "global": global_,
        "casos": casos,
    }


# ── Reporte Markdown ─────────────────────────────────────────────────────────


def _num(valor: float | None) -> str:
    return "n/a" if valor is None else f"{valor:.3f}"


def _ic(ic: list[float] | None) -> str:
    return "—" if not ic else f"[{ic[0]:.3f}, {ic[1]:.3f}]"


def _ids(ids: list[str]) -> str:
    return ", ".join(i.removeprefix("registro-") for i in ids) or "—"


def reporte_markdown(reporte: dict[str, Any]) -> str:
    git = reporte["git"]
    lineas = [
        "# Métricas fijas sin LLM — legal-ground-truth-v0.2",
        "",
        f"- Fecha: {reporte['fecha']}",
        f"- Commit: `{str(git.get('commit', ''))[:7]}`"
        + (" (con cambios sin commit)" if git.get("dirty") else ""),
        f"- Caché de generación: `{reporte.get('respuesta', {}).get('cache', '—')}`",
        "- Intervalos: bootstrap del 95 % sobre los casos, semilla fija.",
    ]
    if corpus := reporte.get("corpus"):
        lineas.append(
            f"- Colección: `{corpus.get('coleccion')}`; recuperación: "
            + ", ".join(f"{k}={v}" for k, v in (corpus.get("recuperacion") or {}).items())
        )
    if aviso := reporte.get("aviso_corpus"):
        lineas.append(f"- **Aviso:** {aviso}")
    lineas.append("")
    comparacion = reporte.get("comparacion", {})
    for seccion, titulo in (
        ("recuperacion", "Recuperación con la pregunta original"),
        ("respuesta", "Grafo completo (caché)"),
    ):
        datos = reporte.get(seccion)
        if not datos:
            continue
        lineas += [f"## {titulo}", ""]
        cab = "| Métrica | Valor | IC 95 % | n |"
        sep = "|---|---:|---|---:|"
        if comparacion:
            cab += " Línea base | Δ | Estado | Casos peor / mejor |"
            sep += "---:|---:|---|---|"
        lineas += [cab, sep]
        for clave, m in datos["global"].items():
            fila = f"| `{clave}` | {_num(m['valor'])} | {_ic(m.get('ic95'))} | {m['n']} |"
            if comparacion:
                c = comparacion.get(clave)
                fila += (
                    f" {_num(c['base'])} | {c['delta']:+.3f} | {c['estado']} | "
                    f"{len(c['casos_peor'])} / {len(c['casos_mejor'])} |"
                    if c
                    else " — | — | — | — |"
                )
            lineas.append(fila)
        lineas.append("")
        for campo in GRUPOS:
            claves = [k for k in DESGLOSE if k in datos["global"]]
            lineas += [
                f"| {campo} | n | " + " | ".join(f"`{k}`" for k in claves) + " |",
                "|---|---:|" + "---:|" * len(claves),
            ]
            for grupo, resumen in datos["por_" + campo].items():
                n = max((resumen[k]["n"] for k in claves), default=0)
                valores = " | ".join(_num(resumen[k]["valor"]) for k in claves)
                lineas.append(f"| {grupo} | {n} | {valores} |")
            lineas.append("")

    lineas += ["## Casos a revisar", ""]
    rec = reporte.get("recuperacion", {}).get("casos", [])
    resp = reporte.get("respuesta", {}).get("casos", [])
    fallos = [f["case_id"] for f in rec if f["acierto_doc_4"] is False]
    fugas = [
        f"{f['case_id']} ({', '.join(f['lugares_4'])})" for f in rec if f["fuga_territorial_4"]
    ]
    sin_resp = [
        f"{f['case_id']} ({', '.join(f['refs_sin_respaldo'])})"
        for f in resp
        if f["refs_sin_respaldo"]
    ]
    lineas += [
        f"- Sin el documento esperado en los 4 fragmentos ({len(fallos)}): {_ids(fallos)}",
        f"- Fuga territorial ({len(fugas)}): {'; '.join(fugas) or '—'}",
        f"- Referencias sin respaldo ({len(sin_resp)}): {'; '.join(sin_resp) or '—'}",
    ]
    for clave, c in comparacion.items():
        if c["casos_peor"]:
            lineas.append(
                f"- Empeoran en `{clave}` frente a la línea base: {_ids(c['casos_peor'])}"
            )
        if c["casos_inestables"]:
            lineas.append(
                f"- Cambian en `{clave}` casos inestables conocidos (ruido de ChromaDB, "
                f"no cuentan): {_ids(c['casos_inestables'])}"
            )
    return "\n".join(lineas) + "\n"


# ── Ejecución ────────────────────────────────────────────────────────────────


def _fragmentos(docs: list[Any]) -> list[dict[str, Any]]:
    return [
        {
            "title": str((d.metadata or {}).get("title", "")),
            "doc_type": (d.metadata or {}).get("doc_type"),
            "texto": d.page_content,
        }
        for d in docs
    ]


def correr_recuperacion(
    casos: list[dict[str, Any]],
    consultas_extra: dict[str, list[str]] | None = None,
) -> list[dict[str, Any]]:
    """Corre el retriever de producción sobre cada caso.

    ``consultas_extra``: consultas adicionales por ``case_id`` —la
    ``enriched_query`` que la caché de generación ya guardó—. Cuando un caso
    trae alguna, se mide además la ruta real de producción (cada consulta
    recuperada por separado y fusionada) y se añaden las métricas ``_multi``.
    Sin ellas esas claves quedan en ``None``, nunca ausentes.
    """
    from rag.core.retriever import get_ensemble_retriever, init_retrievers, vigencia_scope

    init_retrievers()
    vigencia, _ = vigencia_scope()  # mismo corte que el agente; None sin control
    prod = get_ensemble_retriever(k=PROD_K, k_candidates=PROD_K_CANDIDATES, vigencia=vigencia)
    deep = get_ensemble_retriever(k=DEEP_K, k_candidates=DEEP_K, vigencia=vigencia)
    # El top-20 diagnostica la fusión: sin la jerarquía normativa, que movería
    # todas las normas de los 20 al frente y falsearía el MRR. La jerarquía se
    # mide en el top-4 de producción (``prod``).
    if "normativa_primero" in type(deep).model_fields:
        setattr(deep, "normativa_primero", False)  # noqa: B010  (solo en retrievers que lo definen)
    extra = consultas_extra or {}
    filas = []
    for caso in casos:
        top4 = _fragmentos(prod.invoke(caso["pregunta"]))
        titulos_20 = [f["title"] for f in _fragmentos(deep.invoke(caso["pregunta"]))]
        fila = metricas_recuperacion(caso, top4, titulos_20)
        consultas = [caso["pregunta"], *extra.get(caso["id"], ())]
        if len(consultas) > 1:
            # Ruta real del grafo: la pregunta y sus reformulaciones se unen en
            # una sola consulta (``agent._compose_retrieval_query``).
            from rag.core.agent import _compose_retrieval_query

            consulta = _compose_retrieval_query(
                {
                    "question": consultas[0],
                    "standalone_question": None,
                    "enriched_query": "\n".join(consultas[1:]),
                }  # type: ignore[typeddict-item]
            )
            top4_multi = _fragmentos(asyncio.run(prod.ainvoke(consulta)))
            titulos_20_multi = [
                f["title"] for f in _fragmentos(asyncio.run(deep.ainvoke(consulta)))
            ]
            fila.update(metricas_multiconsulta(caso, top4_multi, titulos_20_multi))
        else:
            fila.update(dict.fromkeys(CLAVES_MULTI))
        filas.append(fila)
        print(f"{caso['id']}: acierto={fila['acierto_doc_4']} multi={fila['acierto_doc_4_multi']}")
    return filas


def _seccion(filas: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "global": resumir(filas),
        **{f"por_{campo}": resumir_por(filas, campo) for campo in GRUPOS},
        "casos": filas,
    }


def configuracion_corpus() -> dict[str, Any]:
    """Colección y parámetros de recuperación con que se mide (ver ``rag.config``).

    Se guarda en cada reporte y en la línea base: si dos corridas difieren en
    esto, sus diferencias mezclan corpus o ajuste con cambios de código.
    """
    import inspect

    from rag import config
    from rag.core.retriever import HybridEnsembleRetriever, get_ensemble_retriever

    # Los parámetros viven en el código del retriever (no en variables de
    # entorno): se leen de sus valores por defecto para que el reporte refleje
    # exactamente lo que se midió.
    por_defecto = {
        nombre: p.default
        for nombre, p in inspect.signature(get_ensemble_retriever).parameters.items()
        if p.default is not inspect.Parameter.empty
    }
    # El corte que reciben los retrievers al medir, no el ``None`` de la firma.
    por_defecto["vigencia"] = config.VIGENCIA_FECHA_CORTE
    return {
        "coleccion": config.CHROMA_COLLECTION,
        "modelo_embeddings": config.OLLAMA_EMBEDDING_MODEL,
        "recuperacion": {"rrf_c": HybridEnsembleRetriever.model_fields["c"].default, **por_defecto},
    }


def cargar_referencia(ruta: Path) -> dict[str, Any]:
    """Línea base versionada, o un reporte completo de otra corrida.

    Aceptar un reporte permite comparar «antes» y «después» de integrar una
    actualización del corpus sin reescribir la línea base oficial.
    """
    datos = json.loads(ruta.read_text(encoding="utf-8"))
    if "recuperacion" in datos or "respuesta" in datos:
        return linea_base(datos)
    return dict(datos)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tag", default=None, help="etiqueta de la corrida")
    parser.add_argument("--cache", type=Path, default=CACHE_PATH, help="caché de generación")
    parser.add_argument(
        "--sin-recuperacion", action="store_true", help="no correr el retriever (solo la caché)"
    )
    parser.add_argument(
        "--linea-base", type=Path, default=BASELINE_PATH, help="línea base contra la que comparar"
    )
    parser.add_argument(
        "--guardar-linea-base",
        action="store_true",
        help="guardar esta corrida como la nueva línea base (versionada)",
    )
    parser.add_argument(
        "--fallar-si-regresion",
        action="store_true",
        help="salir con código 1 si alguna métrica es regresión frente a la referencia",
    )
    args = parser.parse_args()
    ruta = tagged(REPORT_PATH, args.tag)  # valida la etiqueta antes de correr

    casos = load_ground_truth_v02()
    por_id = {c["id"]: c for c in casos}
    reporte: dict[str, Any] = {
        "dataset": "legal-ground-truth-v0.2",
        "fecha": datetime.now(UTC).isoformat(),
        "git": git_state(),
        "tag": args.tag,
        "corpus": configuracion_corpus(),
    }
    # La caché se carga antes de recuperar: de ahí salen las consultas
    # enriquecidas con las que se mide la ruta real de producción.
    cache = load_cache(args.cache)
    if not args.sin_recuperacion:
        enriquecidas = {
            r["case_id"]: [consulta]
            for r in cache
            if (consulta := (r.get("enriched_query") or "").strip())
        }
        reporte["recuperacion"] = _seccion(correr_recuperacion(casos, enriquecidas))
    if cache:
        filas_r = [
            metricas_respuesta(
                por_id[r["case_id"]],
                r["answer"],
                r["contexts"] or [],
                r.get("context_titles"),
                r.get("context_block"),
            )
            for r in cache
            if r.get("answer") and r.get("contexts")
        ]
        reporte["respuesta"] = {"cache": str(args.cache), **_seccion(filas_r)}

    if args.guardar_linea_base:
        previa = (
            json.loads(args.linea_base.read_text(encoding="utf-8"))
            if args.linea_base.exists()
            else {}
        )
        nueva = linea_base(reporte, previa.get("inestables"))
        args.linea_base.write_text(
            json.dumps(nueva, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        print(f"Línea base guardada: {args.linea_base}")
    elif args.linea_base.exists():
        base = cargar_referencia(args.linea_base)
        if base.get("corpus") and base["corpus"] != reporte["corpus"]:
            reporte["aviso_corpus"] = (
                "La referencia se midió con otra colección o con otros parámetros de "
                "recuperación: las diferencias no son solo del código."
            )
            print(f"AVISO: {reporte['aviso_corpus']}")
        actual = {**reporte.get("recuperacion", {}).get("global", {})}
        actual.update(reporte.get("respuesta", {}).get("global", {}))
        filas = {f["case_id"]: dict(f) for f in reporte.get("recuperacion", {}).get("casos", [])}
        for f in reporte.get("respuesta", {}).get("casos", []):
            filas.setdefault(f["case_id"], {}).update(f)
        reporte["comparacion"] = comparar(actual, list(filas.values()), base)

    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_text(json.dumps(reporte, ensure_ascii=False, indent=2), encoding="utf-8")
    ruta_md = ruta.with_suffix(".md")
    ruta_md.write_text(reporte_markdown(reporte), encoding="utf-8")
    for seccion in ("recuperacion", "respuesta"):
        for clave, m in reporte.get(seccion, {}).get("global", {}).items():
            estado = reporte.get("comparacion", {}).get(clave, {}).get("estado", "")
            print(f"{seccion:12} {clave:34} {_num(m['valor'])}  (n={m['n']}) {estado}")
    regresiones = [
        k for k, c in reporte.get("comparacion", {}).items() if c["estado"] == "regresion"
    ]
    if regresiones:
        print(f"REGRESIÓN frente a la línea base: {', '.join(regresiones)}")
    en_margen = [
        k for k, c in reporte.get("comparacion", {}).items() if c["estado"] == "peor_en_margen"
    ]
    if en_margen:
        print(f"Empeora dentro del margen (revisar casos): {', '.join(en_margen)}")
    print(f"Reporte: {ruta} y {ruta_md}")
    return 1 if args.fallar_si_regresion and regresiones else 0


if __name__ == "__main__":
    raise SystemExit(main())
