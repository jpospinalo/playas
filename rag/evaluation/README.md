# `evaluation/`: evaluación offline del RAG

Mide la calidad de ATLAS fuera de la ruta de servicio: nada de `backend/` importa este paquete.

## Qué aporta esta rama sobre `corpus` (`4f63c15`)

> La rama se basa en `corpus` en `4f63c15`. `origin/corpus` avanzó después (hoy `96e6281`, 6 commits que tocan `agent.py`, `retriever.py`, `tools.py` y el despliegue) y esos cambios **no** están fusionados aquí.

En `backend/` solo cambian dos archivos; el resto del RAG es el de `corpus`.

| Aporte | Código | Prueba |
|---|---|---|
| La instrucción temporal llega al generador aunque no se recupere ningún fragmento controlado, y pide tratar también las preguntas en pasado sin fecha. Requiere corte configurado y versiones controladas en la colección; no aplica a las respuestas documentales. Su efecto en las respuestas no se ha medido con un LLM | [`agent.py:680-683`](../backend/rag/core/agent.py#L680-L683), [`vigencia.py:88-96`](../backend/rag/core/vigencia.py#L88-L96) | [`test_vigencia.py`](../tests/unit/test_vigencia.py) |
| Comparador offline de recuperación entre paquetes Gold, con control de paridad previo | [`comparar_gold.py`](comparar_gold.py) | [`test_comparar_gold.py`](../tests/unit/test_comparar_gold.py) |
| Métricas fijas sin LLM, con línea base y detección de regresiones | [`metricas_sin_llm.py`](metricas_sin_llm.py) | [`test_metricas_sin_llm.py`](../tests/unit/test_metricas_sin_llm.py) |
| Línea base RAGAS por fases y registro de corridas | [`retrieval_baseline.py`](retrieval_baseline.py), [`generation_cache.py`](generation_cache.py), [`ragas_v02.py`](ragas_v02.py), [`baseline_report.py`](baseline_report.py), [`registro.py`](registro.py) | `test_*.py` del mismo nombre |
| Las herramientas de recuperación aplican el mismo corte de vigencia que el agente (sin él fallan contra el Gold vigente) | [`metricas_sin_llm.py:678`](metricas_sin_llm.py#L678), [`retrieval_baseline.py:93`](retrieval_baseline.py#L93) | [`test_evaluacion_vigencia.py`](../tests/unit/test_evaluacion_vigencia.py) |
| Los dobles de las pruebas de contrato del despliegue funcionan si la ruta del intérprete tiene espacios | pruebas | [`test_corpus_deploy_contract.py`](../tests/unit/test_corpus_deploy_contract.py) |
| Título del caso SM-10 alineado con el documento renombrado en `corpus` | [`ground_truth_v02.py:97`](ground_truth_v02.py#L97) | [`test_metricas_sin_llm.py`](../tests/unit/test_metricas_sin_llm.py) |
| Integración repetible de `corpus` en una rama, con métricas antes y después | [`integrar_corpus.sh`](../../scripts/integrar_corpus.sh) | sin prueba automática |

## Cifras

No hay todavía cifras de calidad del Gold vigente, ni con juez ni sin juez.

**Gold vigente frente a r5: no comparable.** El comparador no reproduce las listas archivadas (BM25 58/58, vector 50/58, top 4 56/58 en [`paridad.json`](resultados/2026-12-27/paridad.json)) y no calcula métricas. Causa y detalle en [`resultados/README.md`](resultados/README.md).

**Métricas sin LLM, línea base archivada** (2026-11-01, retriever anterior a la fusión; [`linea-base-sin-llm-v0.2.json`](data/linea-base-sin-llm-v0.2.json)). El JSON no registra el corpus; el tamaño de 5.862 fragmentos sale de las notas de la época, no de ese archivo:

| Métrica | Valor | IC 95 % | Casos |
|---|---:|---|---:|
| `acierto_doc_4` | 0,586 | 0,448 a 0,707 | 58 |
| `acierto_doc_20` | 0,741 | 0,621 a 0,845 | 58 |
| `mrr_doc_20` | 0,562 | 0,444 a 0,676 | 58 |
| `articulos_4` | 0,075 | 0,006 a 0,158 | 39 |
| `fuga_territorial_4` | 0,045 | 0,000 a 0,106 | 66 |

**RAGAS, juez gpt-5-nano.** Solo existe el CSV [`registro/evaluaciones.csv`](registro/evaluaciones.csv); no hay JSON versionado de estas corridas.

| Corrida | Correctas | Context recall | Faithfulness | Factual F1 | Answer Accuracy |
|---|---:|---:|---:|---:|---:|
| 2026-10-08, corpus anterior | 51/65 | 0,80 | 0,87 | 0,70 | 0,72 |
| 2026-11-01, corpus congelado | 52/65 | 0,85 | 0,88 | 0,66 | 0,73 |

Tablas completas, gráficas y lectura de esas corridas: [`HISTORICO.md`](HISTORICO.md).

## Cómo correr cada herramienta

Preparación, desde `rag/`:

```bash
uv sync --frozen --all-packages --group dev --python 3.12
cp .env.example .env    # trae CHROMA_COLLECTION del Gold vigente y RAG_VIGENCIA_FECHA_CORTE
```

Las que consultan ChromaDB necesitan la colección restaurada según [`data/chroma-releases/README.md`](../../data/chroma-releases/README.md) y Ollama con `embeddinggemma`. Cada comando va como `uv run python -m evaluation.<nombre>`.

| Nombre | Necesita | LLM | Opciones | Salida |
|---|---|---|---|---|
| `comparar_gold` | paquetes de `data/chroma-releases/`; Ollama solo para vectores que falten en `--cache` | no | `--salida` (obligatoria), `--cache`, `--paquete`, `--captura` | JSON en `--salida` |
| `metricas_sin_llm` | ChromaDB y Ollama | no | `--tag`, `--cache`, `--sin-recuperacion`, `--linea-base`, `--guardar-linea-base`, `--fallar-si-regresion` | `results/metricas-sin-llm-v0.2.{json,md}` |
| `retrieval_baseline` | ChromaDB y Ollama | no | `--tag` | `results/retrieval-baseline-v0.2.json` |
| `generation_cache` | ChromaDB, Ollama y clave de LLM | generador | `--limit`, `--concurrency`, `--tag` | `results/generation-cache-v0.2.jsonl` |
| `ragas_v02` | la caché anterior, Ollama y `OPENAI_API_KEY` | juez | `--limit`, `--concurrency`, `--tag`, `--reasoning-effort` | `results/` |
| `baseline_report` | los resultados de las tres anteriores | no | `--tag` | `results/linea-base-v0.2.md` |
| `registro` | los resultados de una corrida | no | `--modelo` (obligatoria), `--tag`, `--fecha` | `registro/evaluaciones.csv`, `docs/REGISTRO_EVALUACIONES.md` |
| `indexar_gold_local` | ChromaDB de evaluación (nunca el desplegado) y Ollama | no | `--gold-dir` | colección `CHROMA_COLLECTION`, distancia coseno |
| `preguntas_reales` | API local levantada y JWT | el de la API | `--api`, `--set`, `--solo`, `--repetir`, `--repeticiones`, `--timeout`, `--token-file`, `--tag` | `results/preguntas-reales-<tag>.{json,md}` |

`make eval-sin-llm` ejecuta `metricas_sin_llm`. `results/` no se versiona; los resultados que se conservan están en `resultados/`.

## Métricas fijas sin LLM

Se corren al cambiar la ingesta, el retriever o los prompts. No llaman a ningún modelo generador ni juez. Comparan contra el ground truth v0.2 del equipo jurídico (66 casos, 27 marcados como revisados).

| Métrica | Qué mide |
|---|---|
| `acierto_doc_4` | El documento esperado está entre los 4 fragmentos, con la pregunta original |
| `acierto_doc_20`, `mrr_doc_20` | Presencia y posición del documento esperado en el top 20 |
| `doc_recall_4` | Fracción de los documentos esperados dentro de los 4 fragmentos |
| `articulos_4` | Fracción de los artículos y normas citados por el equipo jurídico que aparecen en esos fragmentos |
| `docs_distintos_4` | Documentos distintos entre los 4 fragmentos |
| `fuga_territorial_4` | Llega una norma local de un lugar que la pregunta no menciona |
| `*_multi` | Las tres métricas centrales con la consulta que usa el grafo: pregunta y consulta enriquecida (la guardada en la caché) unidas en una sola |
| `acierto_doc_4_grafo`, `articulos_4_grafo` | Lo mismo sobre los fragmentos que recuperó el grafo (requiere caché) |
| `citas_validas` | El validador de producción acepta las citas de la respuesta |
| `respuestas_con_refs_sin_respaldo` | La respuesta cita una norma o artículo que no está en los fragmentos ni en la pregunta |
| `refs_esperadas_en_respuesta` | Referencias del equipo jurídico que la respuesta menciona |
| `fuga_plantilla` | La respuesta filtra texto de las instrucciones internas |

Sin caché de generación (`--cache`) solo se miden las de recuperación con la pregunta original.

- Cada valor global lleva un intervalo de confianza del 95 % por bootstrap (2000 remuestreos, semilla fija) y se desglosa por tipo de pregunta, `revisado` y clase del documento esperado.
- Contra la línea base, cada métrica queda como `igual`, `mejor_en_margen`, `peor_en_margen`, `mejora` o `regresion`; las dos últimas significan que el global sale del intervalo de la referencia. `--fallar-si-regresion` devuelve código 1.
- El reporte avisa si la referencia se midió con otra colección o con otros parámetros, o si no lo registra, como la línea base versionada.
- Los casos cuyo orden cambia entre reinicios de ChromaDB (búsqueda aproximada) van en `inestables` de la línea base y se reportan aparte.

No miden si la respuesta es jurídicamente correcta. Las referencias y los artículos solo aplican a los casos que citan artículos jerárquicos o normas con número y año.

## Preguntas de gente real

[`data/preguntas-reales-v1.json`](data/preguntas-reales-v1.json): 40 casos escritos como preguntaría alguien sin conocimiento jurídico (vagos, con errores, sin lugar ni norma, fuera de tema, sobre normas ausentes, sobre multas y conversaciones de varios turnos). Cada uno declara el comportamiento `esperado` y sus `criterios`. La corrida guarda ruta, latencia, fuentes, citas y texto, y no juzga.

```bash
uv run python -m evaluation.preguntas_reales --token-file <archivo-con-el-JWT> --tag <etiqueta>
```

## Archivos

| Archivo | Qué hace |
|---|---|
| `ground_truth.py`, `data/legal-ground-truth-v0.1.json` | Carga y valida el dataset v0.1 (21 casos) |
| `ground_truth_v02.py`, `data/legal-ground-truth-v0.2.{xlsx,json}` | Genera y valida el dataset v0.2 desde el Excel del equipo jurídico |
| `territorio.py` | Reconoce el lugar de las normas locales para `fuga_territorial_4` |
| `run_paths.py` | Rutas de resultados por `--tag` |
| `ragas_common.py`, `ragas_eval_gemma.py`, `ragas_eval_ollama.py` | Generación compartida y adaptadores RAGAS con juez Gemini/Gemma u Ollama |
| `comparar_rrf.py`, `data/rrf-referencia-v1.json` | Compara pesos RRF sobre listas archivadas; la referencia es la que usa `comparar_gold` |
| `rrf_diagnostic.py` | Diagnóstico de la fusión RRF del retriever híbrido |
| `api_capture.py`, `api_capture_protocol.py` | Capturan respuestas de la API pública (JSON y SSE) |
| `citation_coverage.py` | Cobertura sintáctica de citas en las respuestas |

Comandos y variables de entorno: [`docs/SCRIPTS.md` § Evaluación del RAG](../docs/SCRIPTS.md#evaluación-del-rag).
