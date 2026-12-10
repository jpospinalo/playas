"""Comparación offline y reproducible de pesos RRF sobre listas archivadas.

Uso (desde ``rag/``)::

    uv run python -m evaluation.comparar_rrf
    uv run python -m evaluation.comparar_rrf --bm25 0.5 --vector 0.5 --salida /tmp/rrf

No llama a Chroma, a Ollama ni a ningún LLM, y no genera embeddings: parte de
las listas ordenadas de cada carril (BM25 y vectorial) que se archivaron en una
corrida anterior (``data/rrf-referencia-*.json``). La fusión es la de
producción, ``HybridEnsembleRetriever._fuse``, con ``c`` y ``k`` leídos del
código. Solo cambian los pesos que se pasan por línea de comandos.

Pasos:

1. **Gold.** Calcula la huella del paquete Gold A (ids, textos y metadatos) y
   exige que sea la que declara la referencia. Si las listas se capturaron
   contra otra colección, se detiene.
2. **Paridad.** Recalcula el top 4 con los pesos vigentes de producción y exige
   que coincida, caso por caso y en orden, con el top 4 observado archivado.
   Si algún caso difiere, se detiene y no compara.
3. **Comparación.** Fusiona las mismas listas, con el mismo corte
   (``k_candidates``) y el mismo ``k``, usando los pesos candidatos. Informa
   por caso qué pasajes entran y salen, y el acierto a nivel documento,
   separado por clase (normativa y jurisprudencia).

``construir`` arma un archivo de referencia **nuevo** (``--destino`` obligatorio; nunca
sobrescribe, tampoco ``rrf-referencia-v1.json``) a partir de los JSON del barrido
del 7 de diciembre de 2026 (``carriles.json`` y ``evaluacion-final.json``), que
guardan los carriles como posiciones en el orden de lectura de la colección.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import inspect
import json
import math
import sys
import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from langchain_core.callbacks import CallbackManagerForRetrieverRun
from langchain_core.documents import Document
from langchain_core.retrievers import BaseRetriever

from evaluation.ground_truth_v02 import load_ground_truth_v02
from rag.core.retriever import (
    BM25Retriever,
    HybridEnsembleRetriever,
    _tokenize_bm25,
    get_ensemble_retriever,
)

RAIZ_RAG = Path(__file__).resolve().parents[1]
RAIZ_REPO = RAIZ_RAG.parent
RELEASES = RAIZ_REPO / "data" / "chroma-releases"
REFERENCIA_POR_DEFECTO = Path(__file__).resolve().parent / "data" / "rrf-referencia-v1.json"
FORMATO = "rrf-referencia-v1"
# Huella canónica (JSON con claves ordenadas, sin espacios) de la referencia histórica
# de 769a. Fija su contenido: si alguien la regenera o la edita, la prueba lo detecta.
HUELLA_REFERENCIA_769A = "8aec24bcd9f598b9b4a453134aa8ea1bea13f3e32059081c73316d07a2253028"


def huella_referencia(datos: dict[str, Any]) -> str:
    serial = json.dumps(datos, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(serial.encode()).hexdigest()


CLASES = ("normativa", "jurisprudencia")

_firma = inspect.signature(get_ensemble_retriever)
PESO_BM25_VIGENTE: float = _firma.parameters["bm25_weight"].default
PESO_VECTOR_VIGENTE: float = _firma.parameters["vector_weight"].default
K_VIGENTE: int = _firma.parameters["k"].default
C_VIGENTE: int = HybridEnsembleRetriever.model_fields["c"].default


class ErrorReferencia(RuntimeError):
    """La referencia no se puede usar con este Gold o este código."""


# --------------------------------------------------------------------------
# Gold A
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Gold:
    """Fragmentos del paquete, en el orden del archivo (el de importación)."""

    nombre: str
    docs: dict[str, Document]
    orden: list[str]  # chunk_id de los fragmentos con texto, en orden de lectura
    huella: str


def _nfc(texto: str) -> str:
    return unicodedata.normalize("NFC", texto)


def huella_filas(filas: Iterable[tuple[str, str, dict[str, Any]]]) -> str:
    """SHA-256 de (id, texto, metadatos) ordenados por id.

    Es la huella ``sha256_ids_textos_metadatos`` del barrido: identifica la
    colección contra la que se capturaron las listas.
    """
    serial = sorted(
        (ident, texto or "", json.dumps(meta, sort_keys=True, ensure_ascii=False))
        for ident, texto, meta in filas
    )
    h = hashlib.sha256()
    for ident, texto, meta in serial:
        h.update((ident + "\x1f" + texto + "\x1f" + meta + "\x1e").encode())
    return h.hexdigest()


def cargar_gold(ruta: Path) -> Gold:
    """Lee ``GOLD_A.jsonl.gz`` (primera línea: manifiesto) sin tocar Chroma."""
    archivo = ruta / "GOLD_A.jsonl.gz" if ruta.is_dir() else ruta
    filas: list[tuple[str, str, dict[str, Any]]] = []
    with gzip.open(archivo, "rt", encoding="utf-8") as fh:
        for linea in fh:
            registro = json.loads(linea)
            if "__manifest__" in registro:
                continue
            filas.append((registro["id"], registro["document"], registro["metadata"] or {}))
    docs: dict[str, Document] = {}
    orden: list[str] = []
    for ident, texto, meta in filas:
        if not texto:
            continue  # igual que load_all_docs_from_chroma
        chunk_id = str(meta.get("chunk_id", ident))
        if chunk_id in docs:
            raise ErrorReferencia(f"chunk_id duplicado en el Gold: {chunk_id}")
        docs[chunk_id] = Document(page_content=texto, metadata={**meta, "chunk_id": chunk_id})
        orden.append(chunk_id)
    nombre = (ruta if ruta.is_dir() else ruta.parent).name
    return Gold(nombre=nombre, docs=docs, orden=orden, huella=huella_filas(filas))


def titulo(doc: Document) -> str:
    return _nfc(str(doc.metadata.get("title", "")))


# --------------------------------------------------------------------------
# Fusión de producción
# --------------------------------------------------------------------------


class _ListaFija(BaseRetriever):
    """Sub-retriever que devuelve una lista ya capturada."""

    docs: list[Document]

    def _get_relevant_documents(
        self, query: str, *, run_manager: CallbackManagerForRetrieverRun
    ) -> list[Document]:
        del query, run_manager
        return self.docs


def fusionar(
    bm25: Sequence[Document], vector: Sequence[Document], peso_bm25: float, peso_vector: float
) -> list[str]:
    """Top ``k`` de ``HybridEnsembleRetriever._fuse`` con los pesos dados."""
    fusion = HybridEnsembleRetriever(
        retrievers=[_ListaFija(docs=list(bm25)), _ListaFija(docs=list(vector))],
        weights=[peso_bm25, peso_vector],
        c=C_VIGENTE,
        max_results=K_VIGENTE,
    )
    return [str(d.metadata["chunk_id"]) for d in fusion._fuse([list(bm25), list(vector)])]


# --------------------------------------------------------------------------
# Referencia
# --------------------------------------------------------------------------


def cargar_referencia(ruta: Path) -> dict[str, Any]:
    datos: dict[str, Any] = json.loads(ruta.read_text(encoding="utf-8"))
    if datos.get("formato") != FORMATO:
        raise ErrorReferencia(f"{ruta}: formato {datos.get('formato')!r}, se esperaba {FORMATO}")
    perfil = datos["perfil"]
    vigente = {"c": C_VIGENTE, "k": K_VIGENTE, "bm25": PESO_BM25_VIGENTE}
    archivado = {"c": perfil["c"], "k": perfil["k"], "bm25": perfil["peso_bm25"]}
    if archivado != vigente:
        raise ErrorReferencia(
            f"El perfil archivado {archivado} no es el de producción {vigente}: "
            "la paridad no tendría sentido."
        )
    return datos


def verificar_gold(referencia: dict[str, Any], gold: Gold) -> None:
    esperado = referencia["gold"]
    if gold.huella != esperado["huella_ids_textos_metadatos"]:
        raise ErrorReferencia(
            f"Las listas archivadas se capturaron contra {esperado['paquete']} "
            f"(huella {esperado['huella_ids_textos_metadatos'][:12]}…), pero el Gold dado "
            f"({gold.nombre}) tiene la huella {gold.huella[:12]}…. "
            "No se reproduce ni se compara sobre otro Gold."
        )


def _docs(gold: Gold, ids: Sequence[str], corte: int) -> list[Document]:
    faltan = [i for i in ids[:corte] if i not in gold.docs]
    if faltan:
        raise ErrorReferencia(f"Fragmentos que no están en el Gold: {faltan[:3]}")
    return [gold.docs[i] for i in ids[:corte]]


@dataclass(frozen=True)
class Caso:
    id: str
    clase: str
    parte: str
    esperados: frozenset[str]
    vigente: list[str]
    candidata: list[str]
    titulos: dict[str, str]

    @property
    def entran(self) -> list[str]:
        return [i for i in self.candidata if i not in self.vigente]

    @property
    def salen(self) -> list[str]:
        return [i for i in self.vigente if i not in self.candidata]

    def acierto(self, ids: Sequence[str]) -> bool:
        return any(self.titulos[i] in self.esperados for i in ids)


def comparar(
    referencia: dict[str, Any], gold: Gold, peso_bm25: float, peso_vector: float
) -> tuple[list[Caso], list[dict[str, Any]]]:
    """Devuelve los casos comparados y las diferencias de paridad (vacía si cuadra)."""
    corte = int(referencia["perfil"]["k_candidates"])
    casos: list[Caso] = []
    diferencias: list[dict[str, Any]] = []
    for c in referencia["casos"]:
        bm25 = _docs(gold, c["bm25"], corte)
        vector = _docs(gold, c["vector"], corte)
        vigente = fusionar(bm25, vector, PESO_BM25_VIGENTE, PESO_VECTOR_VIGENTE)
        if vigente != c["top4_observado"]:
            diferencias.append(
                {"id": c["id"], "observado": c["top4_observado"], "reproducido": vigente}
            )
            continue
        candidata = fusionar(bm25, vector, peso_bm25, peso_vector)
        casos.append(
            Caso(
                id=c["id"],
                clase=c["clase"],
                parte=c["parte"],
                esperados=frozenset(_nfc(d) for d in c["documentos_esperados"]),
                vigente=vigente,
                candidata=candidata,
                titulos={i: titulo(gold.docs[i]) for i in {*vigente, *candidata}},
            )
        )
    return casos, diferencias


# --------------------------------------------------------------------------
# Control del carril BM25 (66 casos del banco, sin modelos)
# --------------------------------------------------------------------------


def indice_bm25(gold: Gold, profundidad: int) -> tuple[BM25Retriever, Any]:
    """Índice BM25 como ``_get_bm25_base``: texto + ``keywords_str`` + ``summary``,
    tokenizador y ``BM25Retriever`` de producción, en el orden de lectura del Gold."""
    from rank_bm25 import BM25Okapi

    docs = [gold.docs[i] for i in gold.orden]
    textos = []
    for d in docs:
        partes = [d.page_content]
        if kw := d.metadata.get("keywords_str", ""):
            partes.append(kw)
        if sm := d.metadata.get("summary", ""):
            partes.append(sm)
        textos.append(" ".join(partes))
    vectorizador = BM25Okapi([_tokenize_bm25(t) for t in textos])
    return BM25Retriever(vectorizer=vectorizador, docs=docs, k=profundidad), vectorizador


def control_bm25(
    referencia: dict[str, Any], gold: Gold, preguntas: dict[str, str]
) -> list[dict[str, Any]]:
    """Recalcula el carril BM25 y lo coteja con el archivado, posición por posición.

    Estados por caso:

    - ``igual``: misma lista y mismo orden.
    - ``empate``: solo se intercambian fragmentos con exactamente el mismo puntaje
      (``np.argsort`` sin ``kind`` no garantiza su orden, igual que en producción)
      y todos los intercambios quedan **fuera del corte** (``k_candidates``). Se acepta.
    - ``empate_en_corte``: hay intercambios por empate, pero alguno toca los
      primeros ``k_candidates`` puestos: cambia el orden que entra a la fusión o
      quién entra al corte (p. ej. 8 ↔ 9). Bloquea la comparación.
    - ``distinto``: cualquier otra diferencia. Bloquea la comparación.

    Además, ``empate_latente_en_corte`` marca, aunque la lista coincida, los casos
    donde el puntaje del último puesto del corte es idéntico al del primero que
    queda fuera: el corte depende del desempate de NumPy.
    """
    control = referencia["control_bm25"]
    corte = int(referencia["perfil"]["k_candidates"])
    retriever, vectorizador = indice_bm25(gold, int(control["profundidad"]))
    pos = {i: n for n, i in enumerate(gold.orden)}
    filas: list[dict[str, Any]] = []
    for caso in control["casos"]:
        q = caso["id"]
        archivado: list[str] = caso["bm25"]
        actual = [str(d.metadata["chunk_id"]) for d in retriever.invoke(preguntas[q])]
        puntajes = vectorizador.get_scores(_tokenize_bm25(preguntas[q]))
        latente = len(archivado) > corte and (
            puntajes[pos[archivado[corte - 1]]] == puntajes[pos[archivado[corte]]]
        )
        fila: dict[str, Any] = {"id": q, "empate_latente_en_corte": bool(latente)}
        if actual == archivado:
            filas.append({**fila, "estado": "igual"})
            continue
        if len(actual) != len(archivado):
            filas.append(
                {**fila, "estado": "distinto", "longitudes": [len(archivado), len(actual)]}
            )
            continue
        distintas = [n for n, (a, b) in enumerate(zip(actual, archivado, strict=True)) if a != b]
        empate = sorted(actual) == sorted(archivado) and all(
            puntajes[pos[actual[n]]] == puntajes[pos[archivado[n]]] for n in distintas
        )
        if not empate:
            estado = "distinto"
        elif min(distintas) < corte:
            estado = "empate_en_corte"
        else:
            estado = "empate"
        filas.append(
            {
                **fila,
                "estado": estado,
                "posiciones": [n + 1 for n in distintas],
                "archivado": [archivado[n] for n in distintas],
                "recalculado": [actual[n] for n in distintas],
                "puntajes": [float(puntajes[pos[actual[n]]]) for n in distintas],
            }
        )
    return filas


# --------------------------------------------------------------------------
# Informe
# --------------------------------------------------------------------------


PARTES = ("dev", "test")


def _conteo(grupo: Sequence[Caso]) -> dict[str, Any]:
    return {
        "casos": len(grupo),
        "acierto_vigente": sum(c.acierto(c.vigente) for c in grupo),
        "acierto_candidata": sum(c.acierto(c.candidata) for c in grupo),
        "ganan": [c.id for c in grupo if c.acierto(c.candidata) and not c.acierto(c.vigente)],
        "pierden": [c.id for c in grupo if c.acierto(c.vigente) and not c.acierto(c.candidata)],
    }


def resumen(casos: Sequence[Caso]) -> dict[str, Any]:
    """Acierto por documento (algún documento esperado en el top 4), por clase y por
    partición del split congelado, más los pasajes que entran y salen."""
    salida: dict[str, Any] = {}
    for clase in CLASES:
        grupo = [c for c in casos if c.clase == clase]
        salida[clase] = {
            "metrica": "acierto_documento_top4",
            **_conteo(grupo),
            "por_parte": {p: _conteo([c for c in grupo if c.parte == p]) for p in PARTES},
            "casos_con_cambio_de_pasajes": sum(bool(c.entran) for c in grupo),
            "pasajes_que_entran": sum(len(c.entran) for c in grupo),
            "pasajes_que_salen": sum(len(c.salen) for c in grupo),
        }
    return salida


def _fraccion(r: dict[str, Any], clave: str) -> str:
    return f"{r[clave]}/{r['casos']}"


def lineas_resumen(res: dict[str, Any], peso_bm25: float, peso_vector: float) -> list[str]:
    """Resumen legible: una línea por clase y partición, con los casos que cambian."""
    vig = f"{PESO_BM25_VIGENTE}/{PESO_VECTOR_VIGENTE}"
    cand = f"{peso_bm25}/{peso_vector}"
    lineas = [f"Acierto por documento en el top 4 (vigente {vig} → candidata {cand}):"]
    for clase, r in res.items():
        for parte in PARTES:
            rp = r["por_parte"][parte]
            lineas.append(
                f"  {clase}, {parte}: {_fraccion(rp, 'acierto_vigente')} → "
                f"{_fraccion(rp, 'acierto_candidata')}; ganan {rp['ganan'] or '—'}; "
                f"pierden {rp['pierden'] or '—'}"
            )
        lineas.append(
            f"  {clase}, total: {_fraccion(r, 'acierto_vigente')} → "
            f"{_fraccion(r, 'acierto_candidata')}; entran {r['pasajes_que_entran']} y salen "
            f"{r['pasajes_que_salen']} pasajes"
        )
    return lineas


def _si_no(valor: bool) -> str:
    return "sí" if valor else "no"


def tabla_markdown(casos: Sequence[Caso], peso_bm25: float, peso_vector: float) -> str:
    vig = f"{PESO_BM25_VIGENTE}/{PESO_VECTOR_VIGENTE}"
    cand = f"{peso_bm25}/{peso_vector}"
    res = resumen(casos)
    lineas: list[str] = [
        "Métrica: acierto por documento (algún documento esperado entre los 4 fragmentos).",
        "",
        f"| Clase | Partición | Acierto {vig} | Acierto {cand} | Ganan | Pierden |",
        "|---|---|---|---|---|---|",
    ]
    for clase in CLASES:
        for parte in (*PARTES, "total"):
            r = res[clase] if parte == "total" else res[clase]["por_parte"][parte]
            lineas.append(
                f"| {clase} | {parte} | {_fraccion(r, 'acierto_vigente')} | "
                f"{_fraccion(r, 'acierto_candidata')} | {', '.join(r['ganan']) or '—'} | "
                f"{', '.join(r['pierden']) or '—'} |"
            )
    lineas.append("")
    for clase in CLASES:
        lineas += [
            f"### {clase.capitalize()}",
            "",
            f"| Caso | Parte | Acierto {vig} | Acierto {cand} | Entran | Salen |",
            "|---|---|---|---|---|---|",
        ]
        for c in (c for c in casos if c.clase == clase):
            entran = "<br>".join(f"`{i}`" for i in c.entran) or "—"
            salen = "<br>".join(f"`{i}`" for i in c.salen) or "—"
            lineas.append(
                f"| {c.id} | {c.parte} | {_si_no(c.acierto(c.vigente))} | "
                f"{_si_no(c.acierto(c.candidata))} | {entran} | {salen} |"
            )
        lineas.append("")
    return "\n".join(lineas)


# --------------------------------------------------------------------------
# Construcción de la referencia desde el barrido del 7/12
# --------------------------------------------------------------------------


def construir(
    carriles: dict[str, Any],
    evaluacion: dict[str, Any],
    ground_truth: dict[str, Any],
    gold: Gold,
    origen: dict[str, Any],
) -> dict[str, Any]:
    """Traduce posiciones a ``chunk_id`` y guarda solo lo que usa la comparación."""
    ids_sha = hashlib.sha256("\n".join(gold.orden).encode()).hexdigest()
    if ids_sha != carriles["corpus_ids_sha256"]:
        raise ErrorReferencia("El orden de lectura del Gold no es el de las listas archivadas.")
    huella = carriles["cabecera"]["huella"]
    if huella["sha256_ids_textos_metadatos"] != gold.huella:
        raise ErrorReferencia(f"El Gold {gold.nombre} no es la colección archivada.")
    vigente_cfg = evaluacion["cabecera"]["configuraciones"]["vigente"]
    corte = int(vigente_cfg["k_candidates"])
    clave_bm25 = f"{vigente_cfg['tokenizador']}|{vigente_cfg['k1']}|{vigente_cfg['b']}"
    gt = {c["id"]: c for c in ground_truth["cases"]}
    casos: list[dict[str, Any]] = []
    for parte in ("dev", "test"):
        for fila in evaluacion[parte]["configuraciones"]["vigente"]["por_caso"]:
            q = fila["case_id"]
            casos.append(
                {
                    "id": q,
                    "parte": parte,
                    "clase": fila["clase"],
                    "revisado": gt[q]["revisado"],
                    "documentos_esperados": gt[q]["documentos_esperados"],
                    "bm25": [gold.orden[i] for i in carriles["bm25"][clave_bm25][q][:corte]],
                    "vector": [
                        gold.orden[i] for i in carriles["vector"][vigente_cfg["vector"]][q][:corte]
                    ],
                    "top4_observado": fila["ids_top4"],
                }
            )
    casos.sort(key=lambda c: c["id"])
    return {
        "formato": FORMATO,
        "origen": origen,
        "gold": {
            "paquete": gold.nombre,
            "coleccion_capturada": huella["coleccion"],
            "huella_ids_textos_metadatos": gold.huella,
            "sha256_orden_ids": ids_sha,
        },
        "perfil": {
            "consulta": "pregunta del banco tal cual, sin reformulación ni enriquecimiento",
            "filtro_doc_types": None,
            "ruta": "general (sin radicado, artículo verificado, adopción de planes ni selector)",
            "bm25": {
                "tokenizador": vigente_cfg["tokenizador"],
                "k1": vigente_cfg["k1"],
                "b": vigente_cfg["b"],
            },
            "vector": vigente_cfg["vector"],
            "c": vigente_cfg["c"],
            "peso_bm25": vigente_cfg["bm25_weight"],
            "k": vigente_cfg["k"],
            "k_candidates": corte,
        },
        "split": {"version": "split-recuperacion-v1", "hash": evaluacion["cabecera"]["split_hash"]},
        "control_bm25": {
            "profundidad": carriles["profundidad"],
            "casos": [
                {
                    "id": c["id"],
                    "bm25": [gold.orden[i] for i in carriles["bm25"][clave_bm25][c["id"]]],
                }
                for c in ground_truth["cases"]
            ],
        },
        "casos": casos,
    }


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------


def _cmd_comparar(args: argparse.Namespace) -> int:
    referencia = cargar_referencia(args.referencia)
    ruta_gold = args.gold or RELEASES / referencia["gold"]["paquete"]
    gold = cargar_gold(ruta_gold)
    verificar_gold(referencia, gold)
    print(f"Referencia: {args.referencia.name} (huella {huella_referencia(referencia)[:12]}…)")
    print(f"Gold: {gold.nombre} (huella {gold.huella[:12]}…)")
    control: list[dict[str, Any]] = []
    if "control_bm25" in referencia:
        preguntas = {c["id"]: c["pregunta"] for c in load_ground_truth_v02()}
        control = control_bm25(referencia, gold, preguntas)
        iguales = sum(f["estado"] == "igual" for f in control)
        empates = [f for f in control if f["estado"] == "empate"]
        distintos = [f for f in control if f["estado"] in ("distinto", "empate_en_corte")]
        latentes = [f["id"] for f in control if f["empate_latente_en_corte"]]
        print(
            f"Control BM25 (top {referencia['control_bm25']['profundidad']}): "
            f"{iguales}/{len(control)} iguales, {len(empates)} con empate, "
            f"{len(distintos)} distintos o con empate dentro del corte"
        )
        print(
            f"  empates latentes en el corte {referencia['perfil']['k_candidates']}: {latentes or '—'}"
        )
        for f in empates:
            print(
                f"  empate fuera del corte en {f['id']}, puestos {f['posiciones']}, "
                f"puntaje {f['puntajes'][0]:.6f}"
            )
        if distintos:
            print(
                "El carril BM25 recalculado no es el archivado dentro del corte; no se compara.",
                file=sys.stderr,
            )
            for f in distintos:
                print(json.dumps(f, ensure_ascii=False), file=sys.stderr)
            return 1
    casos, diferencias = comparar(referencia, gold, args.bm25, args.vector)
    total = len(referencia["casos"])
    print(f"Paridad {PESO_BM25_VIGENTE}/{PESO_VECTOR_VIGENTE}: {total - len(diferencias)}/{total}")
    if diferencias:
        print("No se reproduce el top 4 archivado; no se compara.", file=sys.stderr)
        for d in diferencias:
            print(json.dumps(d, ensure_ascii=False), file=sys.stderr)
        return 1
    res = resumen(casos)
    print("\n".join(lineas_resumen(res, args.bm25, args.vector)))
    if args.salida:
        args.salida.mkdir(parents=True, exist_ok=True)
        (args.salida / "tabla.md").write_text(
            tabla_markdown(casos, args.bm25, args.vector), encoding="utf-8"
        )
        detalle = {
            "gold": gold.nombre,
            "pesos_vigentes": [PESO_BM25_VIGENTE, PESO_VECTOR_VIGENTE],
            "pesos_candidatos": [args.bm25, args.vector],
            "c": C_VIGENTE,
            "k": K_VIGENTE,
            "k_candidates": referencia["perfil"]["k_candidates"],
            "control_bm25": control,
            "resumen": res,
            "casos": [
                {
                    "id": c.id,
                    "clase": c.clase,
                    "parte": c.parte,
                    "top4_vigente": c.vigente,
                    "top4_candidata": c.candidata,
                    "entran": c.entran,
                    "salen": c.salen,
                    "acierto_vigente": c.acierto(c.vigente),
                    "acierto_candidata": c.acierto(c.candidata),
                }
                for c in casos
            ],
        }
        (args.salida / "comparacion.json").write_text(
            json.dumps(detalle, ensure_ascii=False, indent=1), encoding="utf-8"
        )
        print(f"Tabla y detalle en {args.salida}")
    return 0


def _cmd_construir(args: argparse.Namespace) -> int:
    destino: Path = args.destino
    if destino.resolve() == REFERENCIA_POR_DEFECTO.resolve():
        raise ErrorReferencia(f"{destino} es la referencia histórica versionada; no se reescribe.")
    if destino.exists():
        raise ErrorReferencia(f"{destino} ya existe; construir no sobrescribe archivos.")
    resultados = args.barrido
    carriles = json.loads((resultados / "carriles.json").read_text(encoding="utf-8"))
    evaluacion = json.loads((resultados / "evaluacion-final.json").read_text(encoding="utf-8"))
    gt = json.loads(args.ground_truth.read_text(encoding="utf-8"))
    gold = cargar_gold(args.gold)
    origen = {
        "barrido": "ATLAS-barrido-e2e-grafo-2026-12-07 (2-barrido/resultados)",
        "commit": carriles["cabecera"]["git"]["commit"],
        "fecha_carriles": carriles["cabecera"]["fecha"],
        "fecha_evaluacion": evaluacion["cabecera"]["fecha"],
    }
    datos = construir(carriles, evaluacion, gt, gold, origen)
    try:
        with destino.open("x", encoding="utf-8") as fh:  # "x": falla si apareció entretanto
            fh.write(json.dumps(datos, ensure_ascii=False, indent=1) + "\n")
    except FileExistsError as exc:
        raise ErrorReferencia(f"{destino} ya existe; construir no sobrescribe archivos.") from exc
    print(f"{len(datos['casos'])} casos → {destino}")
    return 0


PESO_BM25_CANDIDATO = 0.5
PESO_VECTOR_CANDIDATO = 0.5


def _peso(texto: str) -> float:
    """Peso RRF: número finito y no negativo."""
    try:
        valor = float(texto)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"{texto!r} no es un número") from exc
    if not math.isfinite(valor) or valor < 0:
        raise argparse.ArgumentTypeError(f"{texto!r}: el peso debe ser finito y no negativo")
    return valor


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--referencia", type=Path, default=REFERENCIA_POR_DEFECTO)
    parser.add_argument(
        "--gold", type=Path, default=None, help="Paquete Gold A (por defecto, el de la referencia)"
    )
    sub = parser.add_subparsers(dest="comando")
    cmp_ = sub.add_parser("comparar", help="Paridad y comparación (por defecto)")
    # Las mismas opciones valen antes o después de ``comparar``. En el subcomando no
    # llevan valor por defecto (SUPPRESS): si no se escriben ahí, no pisan las de antes.
    for p, por_defecto in ((parser, True), (cmp_, False)):
        p.add_argument(
            "--bm25",
            type=_peso,
            default=PESO_BM25_CANDIDATO if por_defecto else argparse.SUPPRESS,
            help=f"Peso BM25 candidato (por defecto {PESO_BM25_CANDIDATO})",
        )
        p.add_argument(
            "--vector",
            type=_peso,
            default=PESO_VECTOR_CANDIDATO if por_defecto else argparse.SUPPRESS,
            help=f"Peso vectorial candidato (por defecto {PESO_VECTOR_CANDIDATO})",
        )
        p.add_argument(
            "--salida",
            type=Path,
            default=None if por_defecto else argparse.SUPPRESS,
            help="Carpeta para tabla.md y JSON",
        )
    con = sub.add_parser("construir", help="Arma la referencia desde el barrido del 7/12")
    con.add_argument("--barrido", type=Path, required=True, help="Carpeta 2-barrido/resultados")
    con.add_argument(
        "--destino",
        type=Path,
        required=True,
        help="Archivo nuevo para la referencia (no se sobrescribe ninguno existente)",
    )
    con.add_argument(
        "--ground-truth",
        type=Path,
        default=Path(__file__).resolve().parent / "data" / "legal-ground-truth-v0.2.json",
    )
    args = parser.parse_args(argv)
    if args.comando != "construir" and args.bm25 + args.vector == 0:
        parser.error("los pesos --bm25 y --vector no pueden ser ambos cero")
    try:
        if args.comando == "construir":
            if args.gold is None:
                parser.error("construir necesita --gold")
            return _cmd_construir(args)
        return _cmd_comparar(args)
    except ErrorReferencia as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
