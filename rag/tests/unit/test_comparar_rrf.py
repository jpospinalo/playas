"""Pruebas de ``evaluation.comparar_rrf`` sin servicios: Gold sintético y listas fijas."""

from __future__ import annotations

import copy
import gzip
import json
from pathlib import Path
from typing import Any

import pytest

from evaluation import comparar_rrf as cr

# Fragmentos sintéticos: título y clase por id.
_FRAGMENTOS = {
    "v1": ("Sentencia A", "jurisprudencia"),
    "v2": ("Sentencia A", "jurisprudencia"),
    "v3": ("Sentencia B", "jurisprudencia"),
    "v4": ("Sentencia B", "jurisprudencia"),
    "v5": ("Sentencia C", "jurisprudencia"),
    "v6": ("Sentencia C", "jurisprudencia"),
    "v7": ("Sentencia D", "jurisprudencia"),
    "v8": ("Sentencia D", "jurisprudencia"),
    "b1": ("Decreto 2324 de 1984", "normativa"),
    "b2": ("Decreto 2324 de 1984", "normativa"),
    "vacio": ("Ruido", "jurisprudencia"),
}


def _escribir_gold(carpeta: Path) -> Path:
    carpeta.mkdir(parents=True)
    with gzip.open(carpeta / "GOLD_A.jsonl.gz", "wt", encoding="utf-8") as fh:
        fh.write(json.dumps({"__manifest__": "{}"}) + "\n")
        for ident, (titulo, tipo) in _FRAGMENTOS.items():
            texto = "---" if ident == "vacio" else f"texto de {ident}"
            meta = {"chunk_id": ident, "title": titulo, "doc_type": tipo}
            fh.write(json.dumps({"id": ident, "document": texto, "metadata": meta}) + "\n")
    return carpeta


def _referencia(gold: cr.Gold) -> dict[str, Any]:
    vector = ["v1", "v2", "v3", "v4", "v5", "v6", "v7", "v8"]
    return {
        "formato": cr.FORMATO,
        "gold": {"paquete": gold.nombre, "huella_ids_textos_metadatos": gold.huella},
        "perfil": {
            "c": cr.C_VIGENTE,
            "peso_bm25": cr.PESO_BM25_VIGENTE,
            "k": cr.K_VIGENTE,
            "k_candidates": 8,
        },
        "casos": [
            {
                # BM25 trae dos normas propias: con 0,3/0,7 no entran; con 0,5/0,5 sí.
                "id": "caso-norma",
                "parte": "dev",
                "clase": "normativa",
                "documentos_esperados": ["Decreto 2324 de 1984"],
                "bm25": ["b1", "b2", "vacio"],
                "vector": vector,
                "top4_observado": ["v1", "v2", "v3", "v4"],
            },
            {
                # Los dos carriles coinciden: el top 4 no cambia.
                "id": "caso-juris",
                "parte": "test",
                "clase": "jurisprudencia",
                "documentos_esperados": ["Sentencia A"],
                "bm25": ["v1", "v2", "v3", "v4"],
                "vector": vector,
                "top4_observado": ["v1", "v2", "v3", "v4"],
            },
        ],
    }


@pytest.fixture
def entorno(tmp_path: Path) -> tuple[cr.Gold, dict[str, Any], Path, Path]:
    carpeta = _escribir_gold(tmp_path / "gold-a-prueba")
    gold = cr.cargar_gold(carpeta)
    ref = _referencia(gold)
    ruta_ref = tmp_path / "ref.json"
    ruta_ref.write_text(json.dumps(ref), encoding="utf-8")
    return gold, ref, carpeta, ruta_ref


def test_pesos_y_constantes_se_leen_de_produccion() -> None:
    assert (cr.PESO_BM25_VIGENTE, cr.PESO_VECTOR_VIGENTE) == (0.3, 0.7)
    assert cr.C_VIGENTE == 160
    assert cr.K_VIGENTE == 4


def test_gold_descarta_textos_vacios_y_filtra_sin_contenido_al_fusionar(entorno: Any) -> None:
    gold, *_ = entorno
    assert len(gold.orden) == len(_FRAGMENTOS)
    top = cr.fusionar([gold.docs["vacio"]], [gold.docs["v1"]], 0.9, 0.1)
    assert top == ["v1"]


def test_paridad_y_comparacion_por_clase(entorno: Any) -> None:
    gold, ref, *_ = entorno
    casos, diferencias = cr.comparar(ref, gold, 0.5, 0.5)
    assert diferencias == []
    por_id = {c.id: c for c in casos}
    norma = por_id["caso-norma"]
    assert norma.vigente == ["v1", "v2", "v3", "v4"]
    assert norma.entran == ["b1", "b2"]
    assert set(norma.salen) == {"v3", "v4"}
    assert "vacio" not in norma.candidata
    assert por_id["caso-juris"].entran == []

    res = cr.resumen(casos)
    assert res["normativa"]["acierto_vigente"] == 0
    assert res["normativa"]["acierto_candidata"] == 1
    assert res["normativa"]["ganan"] == ["caso-norma"]
    assert res["jurisprudencia"]["pierden"] == []
    assert res["jurisprudencia"]["pasajes_que_entran"] == 0

    tabla = cr.tabla_markdown(casos, 0.5, 0.5)
    assert "### Normativa" in tabla and "`b1`" in tabla


def test_corte_k_candidates_se_respeta(entorno: Any) -> None:
    gold, ref, *_ = entorno
    ref = copy.deepcopy(ref)
    ref["perfil"]["k_candidates"] = 1  # solo b1 y v1 llegan a la fusión
    ref["casos"] = ref["casos"][:1]
    ref["casos"][0]["top4_observado"] = ["v1", "b1"]
    casos, diferencias = cr.comparar(ref, gold, 0.5, 0.5)
    assert diferencias == []
    assert casos[0].candidata == ["b1", "v1"]


def test_sin_paridad_no_compara(entorno: Any, tmp_path: Path) -> None:
    gold, ref, carpeta, _ = entorno
    ref = copy.deepcopy(ref)
    ref["casos"][0]["top4_observado"] = ["v2", "v1", "v3", "v4"]
    ruta = tmp_path / "ref-mala.json"
    ruta.write_text(json.dumps(ref), encoding="utf-8")
    salida = tmp_path / "salida"
    codigo = cr.main(["--referencia", str(ruta), "--gold", str(carpeta), "--salida", str(salida)])
    assert codigo == 1
    assert not salida.exists()


def test_otro_gold_se_rechaza(entorno: Any, tmp_path: Path) -> None:
    _, ref, _, ruta_ref = entorno
    otro = _escribir_gold(tmp_path / "gold-a-otro")
    archivo = otro / "GOLD_A.jsonl.gz"
    lineas = gzip.open(archivo, "rt", encoding="utf-8").read().splitlines()
    fila = json.loads(lineas[1])
    fila["metadata"]["summary"] = "resumen corregido"
    lineas[1] = json.dumps(fila)
    with gzip.open(archivo, "wt", encoding="utf-8") as fh:
        fh.write("\n".join(lineas) + "\n")
    assert cr.main(["--referencia", str(ruta_ref), "--gold", str(otro)]) == 2


def test_perfil_distinto_de_produccion_se_rechaza(entorno: Any, tmp_path: Path) -> None:
    _, ref, *_ = entorno
    ref = copy.deepcopy(ref)
    ref["perfil"]["c"] = 2
    ruta = tmp_path / "ref-c2.json"
    ruta.write_text(json.dumps(ref), encoding="utf-8")
    with pytest.raises(cr.ErrorReferencia):
        cr.cargar_referencia(ruta)


def test_main_escribe_tabla_y_detalle(entorno: Any, tmp_path: Path) -> None:
    _, _, carpeta, ruta_ref = entorno
    salida = tmp_path / "out"
    assert (
        cr.main(["--referencia", str(ruta_ref), "--gold", str(carpeta), "--salida", str(salida)])
        == 0
    )
    detalle = json.loads((salida / "comparacion.json").read_text(encoding="utf-8"))
    assert detalle["pesos_candidatos"] == [0.5, 0.5]
    assert (salida / "tabla.md").exists()


def test_construir_traduce_posiciones_y_verifica_gold(entorno: Any) -> None:
    import hashlib

    gold, *_ = entorno
    pos = {i: n for n, i in enumerate(gold.orden)}
    vigente = {
        "c": 160,
        "bm25_weight": 0.3,
        "k_candidates": 8,
        "tokenizador": "split",
        "k1": 1.5,
        "b": 0.75,
        "vector": "base",
        "k": 4,
    }
    carriles = {
        "profundidad": 30,
        "corpus_ids_sha256": hashlib.sha256("\n".join(gold.orden).encode()).hexdigest(),
        "cabecera": {
            "huella": {"coleccion": "rag_playas", "sha256_ids_textos_metadatos": gold.huella}
        },
        "bm25": {"split|1.5|0.75": {"registro-001": [pos["b1"], pos["v1"]]}},
        "vector": {
            "base": {"registro-001": [pos[f"v{n}"] for n in range(1, 10) if f"v{n}" in pos]}
        },
    }
    evaluacion = {
        "cabecera": {"configuraciones": {"vigente": vigente}, "split_hash": "x"},
        "dev": {
            "configuraciones": {
                "vigente": {
                    "por_caso": [
                        {
                            "case_id": "registro-001",
                            "clase": "normativa",
                            "ids_top4": ["v1", "v2", "v3", "v4"],
                        }
                    ]
                }
            }
        },
        "test": {"configuraciones": {"vigente": {"por_caso": []}}},
    }
    gt = {
        "cases": [
            {
                "id": "registro-001",
                "revisado": True,
                "documentos_esperados": ["Decreto 2324 de 1984"],
            }
        ]
    }
    ref = cr.construir(carriles, evaluacion, gt, gold, {})
    assert ref["casos"][0]["bm25"] == ["b1", "v1"]
    assert ref["gold"]["paquete"] == gold.nombre
    assert ref["control_bm25"]["casos"] == [{"id": "registro-001", "bm25": ["b1", "v1"]}]

    carriles["cabecera"]["huella"]["sha256_ids_textos_metadatos"] = "otra"
    with pytest.raises(cr.ErrorReferencia):
        cr.construir(carriles, evaluacion, gt, gold, {})


def test_referencia_versionada_es_coherente() -> None:
    ref = cr.cargar_referencia(cr.REFERENCIA_POR_DEFECTO)
    casos = ref["casos"]
    assert len(casos) == 58
    assert sum(c["clase"] == "normativa" for c in casos) == 18
    assert {c["parte"] for c in casos} == {"dev", "test"}
    assert all(len(c["top4_observado"]) == cr.K_VIGENTE for c in casos)
    assert all(len(c["bm25"]) <= 8 and len(c["vector"]) == 8 for c in casos)


def test_paridad_con_el_gold_versionado() -> None:
    ref = cr.cargar_referencia(cr.REFERENCIA_POR_DEFECTO)
    carpeta = cr.RELEASES / ref["gold"]["paquete"]
    if not (carpeta / "GOLD_A.jsonl.gz").exists():
        pytest.skip("Paquete Gold no disponible en esta copia")
    gold = cr.cargar_gold(carpeta)
    cr.verificar_gold(ref, gold)
    _, diferencias = cr.comparar(ref, gold, 0.5, 0.5)
    assert diferencias == []


def test_control_bm25_distingue_igual_empate_y_distinto(entorno: Any) -> None:
    gold, *_ = entorno
    retriever, vectorizador = cr.indice_bm25(gold, 30)
    pregunta = "texto de b1"
    actual = [str(d.metadata["chunk_id"]) for d in retriever.invoke(pregunta)]
    puntajes = vectorizador.get_scores(pregunta.split())
    pos = {i: n for n, i in enumerate(gold.orden)}
    # "texto" y "de" están en todos los fragmentos con texto: empatan los que no son b1.
    a, b = actual[1], actual[2]
    assert puntajes[pos[a]] == puntajes[pos[b]]
    empatado = [actual[0], b, a, *actual[3:]]
    distinto = [actual[1], actual[0], *actual[2:]]
    ref = {
        "control_bm25": {
            "profundidad": 30,
            "casos": [
                {"id": "q-igual", "bm25": actual},
                {"id": "q-empate", "bm25": empatado},
                {"id": "q-distinto", "bm25": distinto},
            ],
        }
    }
    preguntas = dict.fromkeys(("q-igual", "q-empate", "q-distinto"), pregunta)
    estados = {f["id"]: f["estado"] for f in cr.control_bm25(ref, gold, preguntas)}
    assert estados == {"q-igual": "igual", "q-empate": "empate", "q-distinto": "distinto"}


def test_control_bm25_con_el_gold_versionado() -> None:
    from evaluation.ground_truth_v02 import load_ground_truth_v02

    ref = cr.cargar_referencia(cr.REFERENCIA_POR_DEFECTO)
    carpeta = cr.RELEASES / ref["gold"]["paquete"]
    if not (carpeta / "GOLD_A.jsonl.gz").exists():
        pytest.skip("Paquete Gold no disponible en esta copia")
    gold = cr.cargar_gold(carpeta)
    preguntas = {c["id"]: c["pregunta"] for c in load_ground_truth_v02()}
    filas = cr.control_bm25(ref, gold, preguntas)
    assert len(filas) == 66
    empates = [f for f in filas if f["estado"] == "empate"]
    assert [f["id"] for f in empates] == ["registro-047"]
    assert empates[0]["posiciones"] == [28, 29]
    assert all(f["estado"] == "igual" for f in filas if f["id"] != "registro-047")
