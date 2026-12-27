"""Pruebas de las métricas deterministas (sin LLM) de ``evaluation.metricas_sin_llm``."""

from __future__ import annotations

import pytest

from evaluation.metricas_sin_llm import (
    CLAVES_MULTI,
    SENTIDO,
    clase_esperada,
    comparar,
    fuga_de_plantilla,
    intervalo_95,
    linea_base,
    metricas_multiconsulta,
    metricas_recuperacion,
    metricas_respuesta,
    norma_local,
    referencias_legales,
    reporte_markdown,
    resumir,
    resumir_por,
    tipos_del_corpus,
)

CARTAGENA = (
    "Por medio del cual se expiden las normas bases para la reglamentación de las "
    "actividades en las playas urbanas y rurales en el Distrito de Cartagena de Indias"
)
REMAC = "Reglamento Maritimo Colombiano REMAC 5-DIMAR (202103)"


def _frag(title: str, texto: str = "", doc_type: str = "normativa") -> dict:
    return {"title": title, "doc_type": doc_type, "texto": texto}


def _caso(**kw) -> dict:
    base = {
        "id": "registro-001",
        "tipo": "5. Aplicación normativa o jurisprudencial",
        "pregunta": "¿Puedo vender en la playa?",
        "respuesta": "",
        "ubicacion_evidencia": "",
        "documentos_esperados": [REMAC],
    }
    return {**base, **kw}


# ── referencias_legales ──────────────────────────────────────────────────────


def test_extrae_normas_con_numero_y_anio_sin_importar_tildes_ni_mayusculas():
    texto = "Según la LEY 768 de 2002 y el Decreto-Ley 2324 de 1984, y la Resolución No. 12 de 2020"
    assert referencias_legales(texto) == {"ley 768/2002", "decreto 2324/1984", "resolucion 12/2020"}


def test_extrae_articulos_con_numeracion_jerarquica():
    texto = "ARTÍCULO 5.3.6.2. Alcance. Ver también los artículos 5.3.6.4 y 5.3.6.15."
    assert referencias_legales(texto) == {"art 5.3.6.2", "art 5.3.6.4", "art 5.3.6.15"}


def test_ignora_articulos_cortos_porque_son_ambiguos_entre_normas():
    assert referencias_legales("el artículo 15 dispone") == set()


def test_ignora_numeros_decimales_y_numerales_de_dos_niveles():
    assert referencias_legales("una franja de 2.5 metros, según el numeral 4.1") == set()


# ── norma_local ──────────────────────────────────────────────────────────────


def test_detecta_el_lugar_de_una_norma_local():
    assert norma_local(_frag(CARTAGENA)) == "cartagena"
    assert norma_local(_frag("Reglamento del Balneario Turístico El Rodadero")) == "santa marta"


def test_la_norma_nacional_y_la_jurisprudencia_no_son_normas_locales():
    assert norma_local(_frag(REMAC)) is None
    assert norma_local(_frag("AP X VS Distrito de Cartagena", doc_type="jurisprudencia")) is None


# ── metricas_recuperacion ────────────────────────────────────────────────────


def test_acierto_y_posicion_del_documento_esperado():
    top4 = [_frag("Otro"), _frag(REMAC, "ARTÍCULO 5.3.6.2. Alcance")]
    fila = metricas_recuperacion(_caso(), top4, ["Otro", REMAC])
    assert fila["acierto_doc_4"] is True
    assert fila["posicion_doc_20"] == 2


def test_cobertura_de_articulos_esperados_en_los_fragmentos():
    caso = _caso(ubicacion_evidencia="Artículos 5.3.6.2 y 5.3.6.4")
    top4 = [_frag(REMAC, "ARTÍCULO 5.3.6.2. Alcance")]
    assert metricas_recuperacion(caso, top4, [REMAC])["articulos_4"] == pytest.approx(0.5)


def test_sin_referencias_esperadas_la_cobertura_no_aplica():
    assert metricas_recuperacion(_caso(), [_frag(REMAC)], [REMAC])["articulos_4"] is None


def test_fuga_territorial_si_llega_norma_local_de_un_lugar_no_mencionado():
    top4 = [_frag(CARTAGENA), _frag(REMAC)]
    assert metricas_recuperacion(_caso(), top4, [])["fuga_territorial_4"] is True


def test_no_hay_fuga_si_la_pregunta_menciona_el_lugar():
    caso = _caso(pregunta="Tengo un evento en Bocagrande, ¿qué permiso necesito?")
    assert metricas_recuperacion(caso, [_frag(CARTAGENA)], [])["fuga_territorial_4"] is False


def test_documentos_distintos_en_el_top_4():
    top4 = [_frag(REMAC), _frag(REMAC), _frag(CARTAGENA)]
    assert metricas_recuperacion(_caso(), top4, [])["docs_distintos_4"] == 2


def test_caso_sin_documento_esperado_no_aplica_acierto():
    fila = metricas_recuperacion(_caso(documentos_esperados=[]), [_frag(REMAC)], [REMAC])
    assert fila["acierto_doc_4"] is None
    assert fila["posicion_doc_20"] is None


# ── metricas_respuesta ───────────────────────────────────────────────────────


def test_referencia_sin_respaldo_en_los_fragmentos():
    fila = metricas_respuesta(
        _caso(),
        answer="Aplica la Ley 768 de 2002 [doc1] y la Ley 99 de 1993 [doc1].",
        contexts=["... la Ley 768 de 2002 dispone ..."],
    )
    assert fila["refs_sin_respaldo"] == ["ley 99/1993"]
    assert fila["citas_validas"] is True


def test_una_referencia_mencionada_en_la_pregunta_no_cuenta_como_sin_respaldo():
    fila = metricas_respuesta(
        _caso(pregunta="¿Qué dice la Ley 99 de 1993?"),
        answer="La Ley 99 de 1993 [doc1] ...",
        contexts=["texto"],
    )
    assert fila["refs_sin_respaldo"] == []


def test_referencia_en_metadatos_del_contexto_si_tiene_respaldo():
    """El modelo ve «Artículo: 5.3.1.2» en el bloque de contexto aunque el texto
    del fragmento no lo repita: citarlo no es inventarlo."""
    fila = metricas_respuesta(
        _caso(),
        answer="El artículo 5.3.1.2 del REMAC [doc1] exige la solicitud.",
        contexts=["La solicitud debe contener copia de..."],
        context_block="[doc1]\nNorma: REMAC 5\nArtículo: 5.3.1.2\nLa solicitud debe contener copia de...",
    )
    assert fila["refs_sin_respaldo"] == []
    assert fila["respuestas_con_refs_sin_respaldo"] is False


def test_sin_bloque_de_contexto_se_mide_contra_los_fragmentos():
    fila = metricas_respuesta(
        _caso(),
        answer="El artículo 5.3.1.2 del REMAC [doc1] exige la solicitud.",
        contexts=["La solicitud debe contener copia de..."],
    )
    assert fila["refs_sin_respaldo"] == ["art 5.3.1.2"]


def test_cita_fuera_de_rango_es_invalida():
    fila = metricas_respuesta(_caso(), answer="Según [doc3].", contexts=["a", "b"])
    assert fila["citas_validas"] is False


def test_referencias_esperadas_presentes_en_la_respuesta():
    caso = _caso(respuesta="Lo regula el artículo 5.3.6.2 y la Ley 768 de 2002.")
    fila = metricas_respuesta(caso, answer="Ver artículo 5.3.6.2 [doc1].", contexts=["x"])
    assert fila["refs_esperadas_en_respuesta"] == pytest.approx(0.5)


# ── resumir ──────────────────────────────────────────────────────────────────


def test_resumir_ignora_los_casos_donde_la_metrica_no_aplica():
    filas = [
        {"acierto_doc_4": True, "articulos_4": None, "mrr_doc_20": 1.0},
        {"acierto_doc_4": False, "articulos_4": 0.5, "mrr_doc_20": 0.0},
        {"acierto_doc_4": None, "articulos_4": None, "mrr_doc_20": None},
    ]
    resumen = resumir(filas, con_intervalo=False)
    assert resumen["acierto_doc_4"] == {"n": 2, "valor": 0.5}
    assert resumen["articulos_4"] == {"n": 1, "valor": 0.5}
    assert resumen["mrr_doc_20"] == {"n": 2, "valor": 0.5}


def test_mrr_es_el_inverso_de_la_posicion_en_el_top_20():
    fila = metricas_recuperacion(_caso(), [_frag("Otro")], ["Otro", "Otro 2", REMAC])
    assert fila["posicion_doc_20"] == 3
    assert fila["mrr_doc_20"] == pytest.approx(1 / 3)
    assert fila["acierto_doc_20"] is True
    assert fila["acierto_doc_4"] is False


def test_mrr_es_cero_si_el_documento_no_esta_en_el_top_20():
    fila = metricas_recuperacion(_caso(), [_frag("Otro")], ["Otro"])
    assert fila["acierto_doc_20"] is False
    assert fila["mrr_doc_20"] == 0.0


def test_doc_recall_con_dos_documentos_esperados():
    caso = _caso(documentos_esperados=[REMAC, "AP X VS DIMAR"])
    fila = metricas_recuperacion(caso, [_frag(REMAC), _frag("Otro")], [REMAC])
    assert fila["doc_recall_4"] == pytest.approx(0.5)
    ambos = metricas_recuperacion(
        caso, [_frag("Otro"), _frag(REMAC), _frag("Otro"), _frag("AP X VS DIMAR")], []
    )
    assert ambos["doc_recall_4"] == pytest.approx(1.0)


def test_clase_del_documento_esperado():
    assert clase_esperada([REMAC]) == "normativa"
    assert clase_esperada(["AP X VS DIMAR"]) == "jurisprudencia"
    assert clase_esperada([REMAC, "AP X VS DIMAR"]) == "mixta"
    assert clase_esperada([]) == "sin documento"


def test_clase_esperada_usa_el_tipo_del_corpus_y_no_solo_el_prefijo_del_titulo():
    # La sentencia de segunda instancia no se titula «AP …»: el prefijo solo
    # la tomaba por normativa; el doc_type de la capa gold la reconoce.
    segunda = "CE 2da AP 2011 842 Gabriel Carrero VS Dimar Erosión Costera"
    assert tipos_del_corpus()[segunda] == "jurisprudencia"
    assert clase_esperada([segunda]) == "jurisprudencia"
    assert set(tipos_del_corpus().values()) <= {"jurisprudencia", "normativa"}


# ── grafo (caché) ────────────────────────────────────────────────────────────


def test_acierto_del_grafo_con_los_titulos_de_la_cache():
    fila = metricas_respuesta(_caso(), "x [doc1]", ["texto"], context_titles=[REMAC])
    assert fila["acierto_doc_4_grafo"] is True
    sin_titulos = metricas_respuesta(_caso(), "x [doc1]", ["texto"])
    assert sin_titulos["acierto_doc_4_grafo"] is None


def test_articulos_en_los_fragmentos_del_grafo():
    caso = _caso(ubicacion_evidencia="Artículos 5.3.6.2 y 5.3.6.4")
    fila = metricas_respuesta(caso, "x [doc1]", ["ARTÍCULO 5.3.6.4. Alcance"])
    assert fila["articulos_4_grafo"] == pytest.approx(0.5)


# ── intervalo y comparación ──────────────────────────────────────────────────


def test_intervalo_es_reproducible_y_contiene_la_media():
    valores = [1.0] * 30 + [0.0] * 30
    ic = intervalo_95(valores)
    assert ic == intervalo_95(valores)
    assert ic is not None and ic[0] < 0.5 < ic[1]


def test_intervalo_no_aplica_con_menos_de_dos_casos():
    assert intervalo_95([1.0]) is None


def test_intervalo_sin_variacion_es_un_punto():
    assert intervalo_95([1.0, 1.0, 1.0]) == [1.0, 1.0]


def _base(valor: float, ic: list[float], casos: dict[str, float]) -> dict:
    return {
        "global": {"acierto_doc_4": {"valor": valor, "n": 2, "ic95": ic}},
        "casos": {"acierto_doc_4": casos},
    }


def test_regresion_si_sale_del_intervalo_hacia_abajo():
    base = _base(0.6, [0.5, 0.7], {"r1": 1.0, "r2": 0.0})
    filas = [{"case_id": "r1", "acierto_doc_4": False}, {"case_id": "r2", "acierto_doc_4": False}]
    c = comparar({"acierto_doc_4": {"valor": 0.4, "n": 2}}, filas, base)["acierto_doc_4"]
    assert c["estado"] == "regresion"
    assert c["delta"] == pytest.approx(-0.2)
    assert c["casos_peor"] == ["r1"]
    assert c["casos_mejor"] == []


def test_dentro_del_intervalo_es_igual_aunque_cambien_casos():
    base = _base(0.5, [0.3, 0.7], {"r1": 1.0, "r2": 0.0})
    filas = [{"case_id": "r1", "acierto_doc_4": False}, {"case_id": "r2", "acierto_doc_4": True}]
    c = comparar({"acierto_doc_4": {"valor": 0.5, "n": 2}}, filas, base)["acierto_doc_4"]
    assert c["estado"] == "igual"
    assert (c["casos_peor"], c["casos_mejor"]) == (["r1"], ["r2"])


def test_empeorar_dentro_del_margen_se_marca_aunque_no_sea_regresion():
    base = _base(0.6, [0.4, 0.8], {"r1": 1.0, "r2": 1.0})
    filas = [{"case_id": "r1", "acierto_doc_4": False}, {"case_id": "r2", "acierto_doc_4": True}]
    c = comparar({"acierto_doc_4": {"valor": 0.5, "n": 2}}, filas, base)["acierto_doc_4"]
    assert c["estado"] == "peor_en_margen"
    assert c["casos_peor"] == ["r1"]


def test_mejorar_dentro_del_margen():
    base = _base(0.5, [0.3, 0.7], {"r1": 0.0, "r2": 1.0})
    filas = [{"case_id": "r1", "acierto_doc_4": True}, {"case_id": "r2", "acierto_doc_4": True}]
    c = comparar({"acierto_doc_4": {"valor": 0.6, "n": 2}}, filas, base)["acierto_doc_4"]
    assert c["estado"] == "mejor_en_margen"


def test_un_caso_inestable_conocido_no_cuenta_como_cambio():
    base = _base(0.5, [0.3, 0.7], {"r1": 1.0, "r2": 0.0})
    base["inestables"] = {"acierto_doc_4": ["r1"]}
    filas = [{"case_id": "r1", "acierto_doc_4": False}, {"case_id": "r2", "acierto_doc_4": False}]
    c = comparar({"acierto_doc_4": {"valor": 0.45, "n": 2}}, filas, base)["acierto_doc_4"]
    assert c["estado"] == "igual"
    assert c["casos_peor"] == []
    assert c["casos_inestables"] == ["r1"]


def test_en_metricas_donde_menos_es_mejor_subir_es_regresion():
    base = {"global": {"fuga_territorial_4": {"valor": 0.05, "n": 2, "ic95": [0.0, 0.1]}}}
    c = comparar({"fuga_territorial_4": {"valor": 0.3, "n": 2}}, [], base)
    assert c["fuga_territorial_4"]["estado"] == "regresion"


# ── reporte de punta a punta ─────────────────────────────────────────────────


def _reporte() -> dict:
    caso_ok = _caso(id="registro-001")
    caso_fuga = _caso(id="registro-002", documentos_esperados=["AP X VS DIMAR"])
    rec = [
        metricas_recuperacion(caso_ok, [_frag(REMAC)], [REMAC]),
        metricas_recuperacion(caso_fuga, [_frag(CARTAGENA)], []),
    ]
    resp = [metricas_respuesta(caso_ok, "La Ley 99 de 1993 [doc1].", ["texto"], [REMAC])]
    seccion = lambda filas: {  # noqa: E731
        "global": resumir(filas),
        **{f"por_{c}": resumir_por(filas, c) for c in ("tipo", "revisado", "clase_esperada")},
        "casos": filas,
    }
    return {
        "dataset": "legal-ground-truth-v0.2",
        "fecha": "2026-10-28",
        "git": {"commit": "abcdef1234", "dirty": False},
        "recuperacion": seccion(rec),
        "respuesta": {"cache": "cache.jsonl", **seccion(resp)},
    }


def test_linea_base_conserva_los_casos_inestables():
    base = linea_base(_reporte(), inestables={"mrr_doc_20": ["registro-058"]})
    assert base["inestables"] == {"mrr_doc_20": ["registro-058"]}
    assert linea_base(_reporte())["inestables"] == {}


def test_linea_base_guarda_global_y_valores_por_caso():
    base = linea_base(_reporte())
    assert base["global"]["acierto_doc_4"]["valor"] == pytest.approx(0.5)
    assert base["casos"]["acierto_doc_4"] == {"registro-001": 1.0, "registro-002": 0.0}
    assert base["casos"]["respuestas_con_refs_sin_respaldo"] == {"registro-001": 1.0}


def test_reporte_markdown_lista_desgloses_y_casos_a_revisar():
    reporte = _reporte()
    md = reporte_markdown(reporte)
    assert "| clase_esperada |" in md
    assert "| jurisprudencia | 1 |" in md
    assert "registro-002 (cartagena)" in md
    assert "registro-001 (ley 99/1993)" in md
    assert "Línea base" not in md


def test_reporte_markdown_compara_contra_la_linea_base():
    reporte = _reporte()
    base = linea_base(reporte)
    filas = reporte["recuperacion"]["casos"]
    reporte["comparacion"] = comparar(reporte["recuperacion"]["global"], filas, base)
    md = reporte_markdown(reporte)
    assert "| Línea base |" in md
    assert "igual" in md


# ── línea de comandos de punta a punta (sin ChromaDB) ───────────────────────


def _cli(monkeypatch, tmp_path, cache_filas: list[dict], *args: str) -> dict:
    import json
    import sys

    import evaluation.metricas_sin_llm as m

    casos = [_caso(id=f"registro-{i:03d}") for i in range(1, 41)]
    cache = tmp_path / "cache.jsonl"
    cache.write_text("\n".join(json.dumps(f) for f in cache_filas), encoding="utf-8")
    monkeypatch.setattr(m, "load_ground_truth_v02", lambda: casos)
    monkeypatch.setattr(m, "git_state", lambda: {"commit": "abc1234", "dirty": False})
    monkeypatch.setattr(m, "REPORT_PATH", tmp_path / "reporte.json")
    argv = ["metricas_sin_llm", "--sin-recuperacion", "--cache", str(cache)]
    argv += ["--linea-base", str(tmp_path / "base.json"), *args]
    monkeypatch.setattr(sys, "argv", argv)
    assert m.main() == 0
    return json.loads((tmp_path / "reporte.json").read_text(encoding="utf-8"))


def _respuestas(inventadas: int) -> list[dict]:
    return [
        {
            "case_id": f"registro-{i:03d}",
            "answer": ("La Ley 99 de 1993 [doc1]." if i <= inventadas else "Según [doc1]."),
            "contexts": ["texto"],
            "context_titles": [REMAC],
        }
        for i in range(1, 41)
    ]


def test_cli_guarda_linea_base_y_detecta_una_regresion(monkeypatch, tmp_path, capsys):
    _cli(monkeypatch, tmp_path, _respuestas(inventadas=2), "--guardar-linea-base")
    assert (tmp_path / "base.json").exists()
    assert (tmp_path / "reporte.md").exists()

    igual = _cli(monkeypatch, tmp_path, _respuestas(inventadas=2))
    assert igual["comparacion"]["respuestas_con_refs_sin_respaldo"]["estado"] == "igual"

    capsys.readouterr()
    peor = _cli(monkeypatch, tmp_path, _respuestas(inventadas=20))
    c = peor["comparacion"]["respuestas_con_refs_sin_respaldo"]
    assert c["estado"] == "regresion"
    assert len(c["casos_peor"]) == 18
    assert "REGRESIÓN frente a la línea base" in capsys.readouterr().out
    assert "Empeoran en `respuestas_con_refs_sin_respaldo`" in (tmp_path / "reporte.md").read_text(
        encoding="utf-8"
    )


def test_cli_al_guardar_otra_linea_base_conserva_los_inestables(monkeypatch, tmp_path):
    import json

    _cli(monkeypatch, tmp_path, _respuestas(inventadas=2), "--guardar-linea-base")
    ruta = tmp_path / "base.json"
    base = json.loads(ruta.read_text(encoding="utf-8"))
    base["inestables"] = {"citas_validas": ["registro-001"]}
    ruta.write_text(json.dumps(base), encoding="utf-8")
    _cli(monkeypatch, tmp_path, _respuestas(inventadas=2), "--guardar-linea-base")
    assert json.loads(ruta.read_text(encoding="utf-8"))["inestables"] == {
        "citas_validas": ["registro-001"]
    }


def test_cli_sin_linea_base_no_compara(monkeypatch, tmp_path):
    reporte = _cli(monkeypatch, tmp_path, _respuestas(inventadas=0))
    assert "comparacion" not in reporte
    assert reporte["respuesta"]["global"]["citas_validas"]["valor"] == 1.0


def test_cli_compara_contra_el_reporte_de_otra_corrida(monkeypatch, tmp_path):
    # «Antes/después» de integrar un update: la referencia es el reporte
    # completo de la corrida anterior, no la línea base versionada.
    import json

    antes = _cli(monkeypatch, tmp_path, _respuestas(inventadas=2))
    assert antes["corpus"]["recuperacion"]["k"] >= 1
    referencia = tmp_path / "antes.json"
    referencia.write_text(json.dumps(antes), encoding="utf-8")
    despues = _cli(
        monkeypatch, tmp_path, _respuestas(inventadas=20), "--linea-base", str(referencia)
    )
    c = despues["comparacion"]["respuestas_con_refs_sin_respaldo"]
    assert c["estado"] == "regresion" and len(c["casos_peor"]) == 18
    assert "aviso_corpus" not in despues


def test_cli_avisa_si_la_referencia_es_de_otro_corpus(monkeypatch, tmp_path, capsys):
    import json

    _cli(monkeypatch, tmp_path, _respuestas(inventadas=2), "--guardar-linea-base")
    ruta = tmp_path / "base.json"
    base = json.loads(ruta.read_text(encoding="utf-8"))
    base["corpus"] = {**base["corpus"], "coleccion": "otra_coleccion"}
    ruta.write_text(json.dumps(base), encoding="utf-8")
    capsys.readouterr()
    reporte = _cli(monkeypatch, tmp_path, _respuestas(inventadas=2))
    assert "otra colección" in reporte["aviso_corpus"]
    assert "AVISO:" in capsys.readouterr().out
    assert "**Aviso:**" in (tmp_path / "reporte.md").read_text(encoding="utf-8")


def test_cli_avisa_si_la_referencia_no_dice_con_que_corpus_se_midio(monkeypatch, tmp_path):
    import json

    _cli(monkeypatch, tmp_path, _respuestas(inventadas=2), "--guardar-linea-base")
    ruta = tmp_path / "base.json"
    base = json.loads(ruta.read_text(encoding="utf-8"))
    del base["corpus"]
    ruta.write_text(json.dumps(base), encoding="utf-8")
    reporte = _cli(monkeypatch, tmp_path, _respuestas(inventadas=2))
    assert "no registra" in reporte["aviso_corpus"]


def test_cli_puede_fallar_ante_una_regresion(monkeypatch, tmp_path):
    import sys

    import evaluation.metricas_sin_llm as m

    _cli(monkeypatch, tmp_path, _respuestas(inventadas=2), "--guardar-linea-base")
    _cli(monkeypatch, tmp_path, _respuestas(inventadas=20))  # sin la opción: 0
    monkeypatch.setattr(sys, "argv", [*sys.argv, "--fallar-si-regresion"])
    assert m.main() == 1


def test_cli_rechaza_una_etiqueta_invalida_antes_de_correr(monkeypatch):
    import sys

    import evaluation.metricas_sin_llm as m

    def no_debe_correr():
        raise AssertionError("corrió los casos con una etiqueta inválida")

    monkeypatch.setattr(m, "load_ground_truth_v02", no_debe_correr)
    monkeypatch.setattr(sys, "argv", ["metricas_sin_llm", "--tag", "MAL tag"])
    with pytest.raises(ValueError, match="Etiqueta"):
        m.main()


# ── Métricas de la ruta de producción (multiconsulta) ────────────────────────


def test_multiconsulta_mide_los_fragmentos_de_la_ruta_de_produccion():
    fila = metricas_multiconsulta(_caso(), [_frag(REMAC, "artículo 5.3.6.2")], [CARTAGENA, REMAC])
    assert fila["acierto_doc_4_multi"] is True
    assert fila["mrr_doc_20_multi"] == 0.5


def test_multiconsulta_sin_documento_esperado_no_aplica():
    fila = metricas_multiconsulta(_caso(documentos_esperados=[]), [_frag(CARTAGENA)], [CARTAGENA])
    assert fila["acierto_doc_4_multi"] is None
    assert fila["mrr_doc_20_multi"] is None


def test_multiconsulta_cubre_los_articulos_esperados():
    caso = _caso(respuesta="según el artículo 5.3.6.2", ubicacion_evidencia="")
    fila = metricas_multiconsulta(caso, [_frag(REMAC, "artículo 5.3.6.2")], [REMAC])
    assert fila["articulos_4_multi"] == 1.0


def test_las_claves_multi_estan_en_el_registro_de_metricas():
    """Si una clave ``_multi`` no está en METRICAS, no se resume ni se compara:
    saldría del reporte en silencio."""
    assert set(CLAVES_MULTI) <= set(SENTIDO)


def test_resumir_incluye_una_metrica_que_falta_en_la_primera_fila():
    """Un caso sin consulta enriquecida no lleva las claves ``_multi``. Si
    ``resumir`` solo mirara la primera fila, la métrica desaparecería del
    reporte por el orden de los casos."""
    filas = [
        {"case_id": "a", "acierto_doc_4": True},
        {"case_id": "b", "acierto_doc_4": True, "acierto_doc_4_multi": True},
    ]
    resumen = resumir(filas, con_intervalo=False)
    assert resumen["acierto_doc_4_multi"] == {"n": 1, "valor": 1.0}


def test_linea_base_tolera_una_fila_sin_una_metrica():
    reporte = {
        "dataset": "d",
        "fecha": "f",
        "git": {},
        "recuperacion": {
            "global": {"acierto_doc_4_multi": {"n": 1, "valor": 1.0}},
            "casos": [
                {"case_id": "a"},
                {"case_id": "b", "acierto_doc_4_multi": True},
            ],
        },
    }
    base = linea_base(reporte)
    assert base["casos"]["acierto_doc_4_multi"] == {"a": None, "b": 1.0}


# ── Fuga de plantilla del prompt ────────────────────────────────────────────


def test_fuga_si_la_respuesta_imprime_docn_literal():
    assert fuga_de_plantilla("Criterio principal — regla en 2–4 oraciones con [docN].") is True


def test_fuga_si_la_respuesta_copia_la_descripcion_de_la_seccion():
    """Lo que de verdad pasó en la línea base: el título con su descripción
    pegada, sin ningún contenido jurídico detrás."""
    assert fuga_de_plantilla("- Criterio principal — regla jurídica central") is True


def test_una_respuesta_con_contenido_real_no_es_fuga():
    texto = (
        "**Criterio principal** — La DIMAR tiene competencia sobre las zonas de bajamar "
        "cuando existe riesgo para el medio marino [doc1][doc3]."
    )
    assert fuga_de_plantilla(texto) is False


def test_la_fuga_entra_en_las_metricas_de_respuesta():
    fila = metricas_respuesta(_caso(), "Criterio principal — regla jurídica central", [], [])
    assert fila["fuga_plantilla"] is True
    assert "fuga_plantilla" in SENTIDO
