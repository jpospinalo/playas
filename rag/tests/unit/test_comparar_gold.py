"""Pruebas de ``evaluation.comparar_gold`` sin servicios: paquetes sintéticos y
vectores de tres dimensiones."""

from __future__ import annotations

import gzip
import hashlib
import json
from pathlib import Path
from typing import Any

import pytest

from evaluation import comparar_gold as cg
from evaluation import comparar_rrf as cr
from rag.core import retriever
from rag.core.vigencia import CONTROL, END, OPEN_END, START

CORTE = "2026-12-21"
CONSULTA = "concesion playa"
VECTOR_CONSULTA = {CONSULTA: [1.0, 0.0, 0.0]}


def _fila(
    ident: str,
    titulo: str,
    texto: str,
    vector: list[float],
    tipo: str = "normativa",
    **meta: Any,
) -> dict[str, Any]:
    return {
        "id": ident,
        "document": texto,
        "metadata": {"chunk_id": ident, "title": titulo, "doc_type": tipo, **meta},
        "embedding": vector,
    }


def _vigencia(inicio: int, fin: int) -> dict[str, Any]:
    return {CONTROL: True, START: inicio, END: fin}


def _filas(controlado: bool) -> list[dict[str, Any]]:
    viejo = _vigencia(20000101, 20200101) if controlado else {}
    nuevo = _vigencia(20200101, OPEN_END) if controlado else {}
    return [
        _fila("derogado", "Norma vieja", "concesion playa texto anterior", [1.0, 0, 0], **viejo),
        _fila("vigente", "Norma nueva", "concesion playa texto actual", [0.9, 0.1, 0], **nuevo),
        _fila("s1", "Sentencia A", "concesion de un muelle", [0.5, 0.5, 0], "jurisprudencia"),
        _fila("s2", "Sentencia A", "erosion costera", [0.0, 1.0, 0], "jurisprudencia"),
        _fila("s3", "Sentencia B", "ruido ambiental", [0.0, 0.0, 1.0], "jurisprudencia"),
        _fila("s4", "Sentencia C", "pesca artesanal", [0.1, 0.0, 0.9], "jurisprudencia"),
        _fila("s5", "Sentencia C", "vertimientos al mar", [0.0, 0.5, 0.5], "jurisprudencia"),
        _fila("s6", "Sentencia C", "turismo nautico", [0.0, 0.4, 0.6], "jurisprudencia"),
    ]


def _paquete(carpeta: Path, filas: list[dict[str, Any]], **cambios: Any) -> Path:
    """Escribe un paquete mínimo con las huellas que exige el manifiesto."""
    carpeta.mkdir(parents=True)
    datos = carpeta / "GOLD_A.jsonl.gz"
    with gzip.open(datos, "wt", encoding="utf-8") as fh:
        fh.write(json.dumps({"__manifest__": {}}) + "\n")
        for fila in filas:
            fh.write(json.dumps(fila) + "\n")
    tipos: dict[str, int] = {}
    for fila in filas:
        tipo = fila["metadata"]["doc_type"]
        tipos[tipo] = tipos.get(tipo, 0) + 1
    manifiesto = {
        "content": {"records": len(filas), "dimension": 3, "doc_types": tipos},
        "embedding": {"model": "embeddinggemma:latest", "model_digest": "d1"},
        "files": {
            datos.name: {
                "bytes": datos.stat().st_size,
                "sha256": hashlib.sha256(datos.read_bytes()).hexdigest(),
            }
        },
        **cambios,
    }
    (carpeta / "manifest.json").write_text(json.dumps(manifiesto), encoding="utf-8")
    return carpeta


@pytest.fixture
def controlado(tmp_path: Path) -> cg.Paquete:
    return cg.cargar_paquete(_paquete(tmp_path / "gold-nuevo", _filas(True)))


@pytest.fixture
def sin_control(tmp_path: Path) -> cg.Paquete:
    return cg.cargar_paquete(_paquete(tmp_path / "gold-viejo", _filas(False)))


def _recuperar(paquete: cg.Paquete, pregunta: str = CONSULTA) -> cg.Recuperacion:
    vectores = {pregunta: [1.0, 0.0, 0.0]}
    return cg.recuperar(paquete, {"q": pregunta}, vectores, CORTE)["q"]


# --------------------------------------------------------------------------
# Paquete y huellas
# --------------------------------------------------------------------------


def test_cargar_paquete_alinea_vectores_con_fragmentos(controlado: cg.Paquete) -> None:
    assert controlado.nombre == "gold-nuevo"
    assert controlado.gold.orden == ["derogado", "vigente", "s1", "s2", "s3", "s4", "s5", "s6"]
    assert controlado.vectores.shape == (8, 3)
    assert controlado.controlado


def test_paquete_alterado_se_rechaza(tmp_path: Path) -> None:
    ruta = _paquete(tmp_path / "gold-x", _filas(False))
    with gzip.open(ruta / "GOLD_A.jsonl.gz", "at", encoding="utf-8") as fh:
        fh.write(json.dumps(_fila("extra", "X", "x", [1.0, 0, 0])) + "\n")
    with pytest.raises(cg.ErrorComparacion, match="huella"):
        cg.cargar_paquete(ruta)


def test_conteo_distinto_del_manifiesto_se_rechaza(tmp_path: Path) -> None:
    contenido = {"records": 9, "dimension": 3, "doc_types": {}}
    ruta = _paquete(tmp_path / "gold-x", _filas(False), content=contenido)
    with pytest.raises(cg.ErrorComparacion, match="registros"):
        cg.cargar_paquete(ruta)


def test_historicos_son_los_de_fin_anterior_o_igual_al_corte(controlado: cg.Paquete) -> None:
    assert cg.historicos(controlado, CORTE) == {"derogado"}


# --------------------------------------------------------------------------
# Camino de producción
# --------------------------------------------------------------------------


def test_el_indice_de_control_es_el_del_gold_desplegado() -> None:
    assert cg.hnsw_desplegado()["ef_search"] == 800


def test_por_defecto_compara_la_referencia_r5_y_el_gold_desplegado() -> None:
    versiones = json.loads(cg.VERSIONES_GOLD.read_text(encoding="utf-8"))
    assert cg.PAQUETES_POR_DEFECTO == (
        "gold-a-769a847f096b",
        "gold-a-86418c3fce3d",
        versiones["paquete"],
    )


def test_perfil_sale_de_las_firmas_de_produccion() -> None:
    from rag.api.schemas import QueryRequest

    perfil = cg.perfil_produccion()
    assert perfil.k == QueryRequest.model_fields["k"].default
    assert perfil.k_candidates == QueryRequest.model_fields["k_candidates"].default
    assert (perfil.peso_bm25, perfil.peso_vector) == (
        cr.PESO_BM25_VIGENTE,
        cr.PESO_VECTOR_VIGENTE,
    )
    assert perfil.c == cr.C_VIGENTE


def test_sin_control_el_texto_viejo_compite(sin_control: cg.Paquete) -> None:
    r = _recuperar(sin_control)
    assert r.top[0] == "derogado"
    assert r.vector[:3] == ["derogado", "vigente", "s1"]


def test_con_vigencia_el_derogado_no_entra_en_ningun_carril(controlado: cg.Paquete) -> None:
    r = _recuperar(controlado)
    assert "derogado" not in r.bm25 + r.vector + r.top
    assert r.top[0] == "vigente"
    assert r.sin_recuperacion is None


def test_pedir_el_texto_original_tambien_recupera_solo_lo_vigente(
    controlado: cg.Paquete,
) -> None:
    r = _recuperar(controlado, "texto original de la concesion playa")
    assert r.top[0] == "vigente"
    assert "derogado" not in r.bm25 + r.vector + r.top


def test_brecha_documentada_no_recupera(controlado: cg.Paquete) -> None:
    r = _recuperar(controlado, "¿Qué dice el artículo 5.3.2.16 sobre la concesion?")
    assert r.top == [] and r.bm25 == [] and r.vector == []
    assert r.sin_recuperacion and "5.3.2.16" in r.sin_recuperacion


def test_el_modulo_de_produccion_queda_como_estaba(sin_control: cg.Paquete) -> None:
    antes = (
        retriever._bm25_base,
        retriever.load_all_docs_from_chroma,
        retriever.get_vector_retriever,
        retriever.VIGENCIA_FECHA_CORTE,
    )
    _recuperar(sin_control)
    assert antes == (
        retriever._bm25_base,
        retriever.load_all_docs_from_chroma,
        retriever.get_vector_retriever,
        retriever.VIGENCIA_FECHA_CORTE,
    )


def test_quitar_control_es_la_ablacion_sin_filtro(controlado: cg.Paquete) -> None:
    libre = cg.sin_filtro(controlado)
    assert not libre.controlado
    assert controlado.controlado  # no modifica el original
    assert _recuperar(libre).top[0] == "derogado"


def test_rangos_dan_el_mejor_puesto_del_documento_en_cada_carril(
    sin_control: cg.Paquete,
) -> None:
    rangos = cg.rangos(sin_control, CONSULTA, VECTOR_CONSULTA, CORTE, {"Sentencia A"})
    assert rangos["vector"] == 3
    assert rangos["bm25"] == 3


# --------------------------------------------------------------------------
# Vectores de consulta
# --------------------------------------------------------------------------


IDENTIDAD = {"digest": "d1", "ollama_version": "9.9"}


def test_vectores_se_calculan_una_vez_y_quedan_en_cache(tmp_path: Path) -> None:
    cache = tmp_path / "c.json"
    llamadas: list[str] = []

    def embeber(texto: str) -> list[float]:
        llamadas.append(texto)
        return [float(len(texto)), 0.0]

    args: dict[str, Any] = {
        "cache": cache,
        "digest": "d1",
        "identidad": lambda: IDENTIDAD,
        "dispositivo": lambda: "cpu",
    }
    uno = cg.vectores_de_consulta(["a", "bb", "a"], embeber=embeber, **args)
    dos = cg.vectores_de_consulta(["bb", "a"], embeber=embeber, **args)
    assert llamadas == ["a", "bb"]
    assert uno == dos == {"a": [1.0, 0.0], "bb": [2.0, 0.0]}
    guardado = json.loads(cache.read_text())
    assert guardado["digest"] == "d1" and guardado["ollama_version"] == "9.9"
    assert guardado["dispositivo"] == "cpu"


def test_no_mezcla_vectores_de_cpu_y_gpu_en_la_misma_cache(tmp_path: Path) -> None:
    args: dict[str, Any] = {
        "cache": tmp_path / "c.json",
        "digest": "d1",
        "embeber": lambda _: [1.0],
        "identidad": lambda: IDENTIDAD,
    }
    cg.vectores_de_consulta(["a"], dispositivo=lambda: "cpu", **args)
    with pytest.raises(cg.ErrorComparacion, match="dispositivo"):
        cg.vectores_de_consulta(["b"], dispositivo=lambda: "gpu", **args)


def test_cache_de_otro_modelo_se_rechaza(tmp_path: Path) -> None:
    cache = tmp_path / "c.json"
    cg.vectores_de_consulta(
        ["a"],
        cache=cache,
        digest="d1",
        embeber=lambda _: [1.0],
        identidad=lambda: IDENTIDAD,
        dispositivo=lambda: "cpu",
    )
    with pytest.raises(cg.ErrorComparacion, match="digest"):
        cg.vectores_de_consulta(["a"], cache=cache, digest="otro", embeber=lambda _: [1.0])


def test_no_calcula_con_un_modelo_que_no_es_el_del_paquete(tmp_path: Path) -> None:
    with pytest.raises(cg.ErrorComparacion, match="digest"):
        cg.vectores_de_consulta(
            ["a"],
            cache=tmp_path / "c.json",
            digest="otro",
            embeber=lambda _: [1.0],
            identidad=lambda: IDENTIDAD,
        )


# --------------------------------------------------------------------------
# Paridad
# --------------------------------------------------------------------------


def _referencia(paquete: cg.Paquete, r: cg.Recuperacion) -> dict[str, Any]:
    return {
        "gold": {
            "paquete": paquete.nombre,
            "huella_ids_textos_metadatos": paquete.gold.huella,
        },
        "perfil": {"k_candidates": 8},
        "casos": [{"id": "q", "bm25": r.bm25, "vector": r.vector, "top4_observado": r.top}],
    }


def test_paridad_sin_diferencias(sin_control: cg.Paquete) -> None:
    r = _recuperar(sin_control)
    assert cg.paridad(_referencia(sin_control, r), sin_control, {"q": r}) == []


@pytest.mark.parametrize(
    "lista, carril", [("bm25", "bm25"), ("vector", "vector"), ("top4_observado", "top4")]
)
def test_paridad_señala_el_carril_distinto(
    sin_control: cg.Paquete, lista: str, carril: str
) -> None:
    r = _recuperar(sin_control)
    ref = _referencia(sin_control, r)
    ref["casos"][0][lista] = list(reversed(ref["casos"][0][lista]))
    assert [d["carril"] for d in cg.paridad(ref, sin_control, {"q": r})] == [carril]


def test_paridad_exige_el_mismo_gold(sin_control: cg.Paquete, controlado: cg.Paquete) -> None:
    r = _recuperar(sin_control)
    with pytest.raises(cr.ErrorReferencia):
        cg.paridad(_referencia(sin_control, r), controlado, {"q": r})


# --------------------------------------------------------------------------
# Colección capturada
# --------------------------------------------------------------------------


class _Coleccion:
    """Imita lo que se usa de una colección de Chroma: ``count``, ``get`` y ``query``."""

    def __init__(self, filas: list[dict[str, Any]]) -> None:
        self.filas = filas
        self.filtros: list[Any] = []

    def count(self) -> int:
        return len(self.filas)

    def get(self, *, include: list[str], limit: int, offset: int) -> dict[str, list[Any]]:
        lote = self.filas[offset : offset + limit]
        return {
            "ids": [f["id"] for f in lote],
            "documents": [f["document"] for f in lote],
            "metadatas": [f["metadata"] for f in lote],
            "embeddings": [f["embedding"] for f in lote],
        }

    def query(self, **kwargs: Any) -> dict[str, list[list[str]]]:
        self.filtros.append(kwargs["where"])
        return {"ids": [["s3", "s1"][: kwargs["n_results"]]]}


def test_huella_de_vectores_es_la_del_barrido() -> None:
    serial = "a\x1f1.000000,0.000000\x1eb\x1f0.333333,0.500000\x1e"
    filas = [("b", [1 / 3, 0.5]), ("a", [1.0, 0.0])]  # el orden de entrada no importa
    assert cg.huella_vectores(filas) == hashlib.sha256(serial.encode()).hexdigest()


def test_captura_se_lee_y_se_coteja_con_las_dos_huellas(sin_control: cg.Paquete) -> None:
    filas = _filas(False)
    huella = cg.huella_vectores((f["id"], f["embedding"]) for f in filas)
    captura = cg.leer_captura(_Coleccion(filas), sin_control, huella)
    assert captura.vectores.shape == sin_control.vectores.shape
    with pytest.raises(cg.ErrorComparacion, match="vectores"):
        cg.leer_captura(_Coleccion(filas), sin_control, "otra")
    filas[0]["document"] = "otro texto"
    with pytest.raises(cg.ErrorComparacion, match="textos"):
        cg.leer_captura(_Coleccion(filas), sin_control, huella)


def test_carril_de_coleccion_usa_su_indice_y_el_filtro(sin_control: cg.Paquete) -> None:
    coleccion = _Coleccion(_filas(False))
    r = cg.recuperar(
        sin_control,
        {"q": CONSULTA},
        VECTOR_CONSULTA,
        CORTE,
        cg.carril_chroma(coleccion),
    )["q"]
    assert r.vector == ["s3", "s1"]
    assert coleccion.filtros and set(coleccion.filtros) == {None}


def test_diferencia_de_vectores_entre_paquete_y_captura(sin_control: cg.Paquete) -> None:
    filas = _filas(False)
    filas[4]["embedding"] = [0.0, 1.0, 0.0]  # s3 cambia de dirección
    huella = cg.huella_vectores((f["id"], f["embedding"]) for f in filas)
    captura = cg.leer_captura(_Coleccion(filas), sin_control, huella)
    d = cg.distancia_vectores(sin_control, captura)
    assert d["total"] == 8 and d["distintos"] == 1
    assert d["coseno_minimo"] == pytest.approx(0.0)


def test_brecha_de_similitud_de_un_intercambio(sin_control: cg.Paquete) -> None:
    brecha = cg.brecha_similitud(sin_control, [1.0, 0.0, 0.0], ["s1", "s2"], ["s2", "s1"])
    assert brecha == pytest.approx(0.7071, abs=1e-4)


@pytest.mark.parametrize(
    "estricta, top4_captura, forzar, esperado",
    [
        (True, None, False, True),
        (False, None, True, False),  # sin control de captura no hay cómo justificarlo
        (False, True, False, False),  # nunca continúa solo
        (False, True, True, True),
        (False, False, True, False),  # ni forzado si el top 4 no se reproduce
    ],
)
def test_compuerta_de_paridad(
    estricta: bool, top4_captura: bool | None, forzar: bool, esperado: bool
) -> None:
    assert cg.puede_comparar(estricta, top4_captura, forzar) is esperado


def test_la_paridad_la_decide_la_captura(
    sin_control: cg.Paquete, monkeypatch: pytest.MonkeyPatch
) -> None:
    filas = _filas(False)
    coleccion = _Coleccion(filas)
    preguntas = {"q": CONSULTA}
    capturado = cg.recuperar(
        sin_control, preguntas, VECTOR_CONSULTA, CORTE, cg.carril_chroma(coleccion)
    )["q"]
    referencia = _referencia(sin_control, capturado)
    del_paquete = _recuperar(sin_control)
    args = (referencia, sin_control, {"q": del_paquete}, preguntas, VECTOR_CONSULTA, CORTE, [])

    sin_captura = cg.informe_de_paridad(*args, None)
    assert sin_captura["paridad"] is False and sin_captura["control_captura"] is None

    huella = cg.huella_vectores((f["id"], f["embedding"]) for f in filas)
    monkeypatch.setattr(cg, "HUELLA_VECTORES_CAPTURA", huella)
    monkeypatch.setattr(cg, "_coleccion_remota", lambda _: coleccion)
    con_captura = cg.informe_de_paridad(*args, "http://x/c")
    assert con_captura["paridad"] is True
    assert con_captura["control_captura"]["top4_y_bm25_identicos"] is True
    assert con_captura["listas_iguales"]["colección capturada"] == {
        "bm25": 1,
        "vector": 1,
        "top4": 1,
    }
    assert con_captura["diferencias"]  # las del paquete se conservan a la vista


# --------------------------------------------------------------------------
# Métricas y comparación
# --------------------------------------------------------------------------


def _rec(top: list[str], bm25: list[str], vector: list[str]) -> cg.Recuperacion:
    return cg.Recuperacion(bm25=bm25, vector=vector, top=top, sin_recuperacion=None)


def test_medidas_por_caso(sin_control: cg.Paquete) -> None:
    casos = [cg.Caso("a", "jurisprudencia", "dev", frozenset({"Sentencia A"}))]
    recs = {"a": _rec(["s3", "s1", "s2"], ["s3"], ["s1"])}
    assert cg.medidas(sin_control, casos, recs) == {
        "a": {"acierto_top4": 1.0, "acierto_candidatos": 1.0, "mrr_top4": 0.5}
    }


def test_medidas_distinguen_candidatos_de_top4(sin_control: cg.Paquete) -> None:
    casos = [cg.Caso("a", "jurisprudencia", "dev", frozenset({"Sentencia C"}))]
    recs = {"a": _rec(["s1"], ["s1"], ["s4"])}
    assert cg.medidas(sin_control, casos, recs)["a"] == {
        "acierto_top4": 0.0,
        "acierto_candidatos": 1.0,
        "mrr_top4": 0.0,
    }


def _medida(acierto: float) -> dict[str, float]:
    return {"acierto_top4": acierto, "acierto_candidatos": 1.0, "mrr_top4": acierto}


def test_comparacion_pareada_cuenta_ganados_perdidos_y_es_reproducible() -> None:
    casos = [
        cg.Caso("a", "normativa", "dev", frozenset()),
        cg.Caso("b", "normativa", "test", frozenset()),
        cg.Caso("c", "jurisprudencia", "test", frozenset()),
    ]
    antes = {"a": _medida(0), "b": _medida(1), "c": _medida(0)}
    despues = {"a": _medida(1), "b": _medida(0), "c": _medida(1)}
    uno = cg.comparar_medidas(casos, antes, despues)
    assert uno == cg.comparar_medidas(casos, antes, despues)
    total = uno["total"]["acierto_top4"]
    assert total["ganan"] == ["a", "c"] and total["pierden"] == ["b"]
    assert total["diferencia"] == pytest.approx(1 / 3)
    assert total["ic95"][0] < 0 < total["ic95"][1]
    assert total["p_signo"] == 1.0
    assert uno["normativa"]["acierto_top4"]["diferencia"] == 0.0
    assert uno["jurisprudencia/test"]["n"] == 1


def test_sin_diferencias_el_intervalo_es_cero() -> None:
    casos = [cg.Caso("a", "normativa", "dev", frozenset())]
    igual = {"a": _medida(1)}
    total = cg.comparar_medidas(casos, igual, igual)["total"]["acierto_top4"]
    assert total["ic95"] == [0.0, 0.0] and total["p_signo"] == 1.0


def test_prueba_de_signos_exacta() -> None:
    assert cg.p_signo(4, 0) == pytest.approx(0.125)
    assert cg.p_signo(0, 6) == pytest.approx(0.03125)
    assert cg.p_signo(0, 0) == 1.0


def test_conteo_de_textos_historicos_en_el_top4() -> None:
    recs = {"a": _rec(["viejo", "x"], [], []), "b": _rec(["x"], [], []), "c": _rec([], [], [])}
    assert cg.contar_historicos(recs, {"viejo"}) == {
        "preguntas": 3,
        "preguntas_con_historico": 1,
        "fragmentos_historicos_en_top4": 1,
        "detalle": {"a": ["viejo"]},
    }


def test_preguntas_reales_separa_los_turnos(tmp_path: Path) -> None:
    ruta = tmp_path / "p.json"
    ruta.write_text(
        json.dumps(
            {
                "items": [
                    {"id": "PR-1", "pregunta": "uno"},
                    {"id": "PR-2", "turnos": [{"pregunta": "dos"}, {"pregunta": "tres"}]},
                ]
            }
        ),
        encoding="utf-8",
    )
    assert cg.preguntas_reales(ruta) == {"PR-1": "uno", "PR-2#1": "dos", "PR-2#2": "tres"}
