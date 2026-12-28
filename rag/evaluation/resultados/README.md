# Resultados versionados

Salidas de `evaluation/comparar_gold.py` sobre los paquetes Gold de `data/chroma-releases/`.

## Gold vigente frente a r5: no comparable

No hay cifras de recuperación que comparen `gold-a-f1f52a8d992d` (vigente) con
`gold-a-86418c3fce3d` (r5). El comparador exige primero reproducir las listas archivadas en
`evaluation/data/rrf-referencia-v1.json` con el paquete de esa referencia
(`gold-a-769a847f096b`). No las reprodujo y terminó con código 1 sin calcular métricas de
ningún paquete. No se relajaron tolerancias ni se usó `--continuar-sin-paridad`.

### Paridad medida (58 casos)

| Corrida | Commit | BM25 | Vector | Top 4 | `paridad` |
|---|---|---:|---:|---:|---|
| [2026-12-27](2026-12-27/paridad.json), vectores del paquete | `6950bc8` | 58/58 | 50/58 | 56/58 | `false` |
| [2026-12-26](2026-12-26/paridad-con-coleccion-capturada.json), vectores del paquete | `fa73652` | 58/58 | 50/58 | 56/58 | `false` |
| [2026-12-26](2026-12-26/paridad-con-coleccion-capturada.json), colección capturada | `fa73652` | 58/58 | 57/58 | 58/58 | `false` |

El commit `fa73652` no está en el historial de esta rama: vive en `evaluacion/revision-2026-12-24`.

El control BM25 de 30 posiciones coincidió en 66 de 66 preguntas en las dos corridas.

### Las 10 diferencias con vectores del paquete

Son 8 listas vectoriales y 2 listas top 4 (`registro-003` y `registro-066`), idénticas en las
dos corridas. La brecha es la mayor diferencia de coseno entre los fragmentos que ocupan el
mismo puesto.

| Caso | Carril | Cambio | Brecha |
|---|---|---|---:|
| registro-003 | vector, top 4 | mismos fragmentos, otro orden | 0,000232 |
| registro-010 | vector | 2 fragmentos distintos | 0,011218 |
| registro-015 | vector | 1 fragmento distinto | 0,000528 |
| registro-019 | vector | mismos fragmentos, otro orden | 0,000088 |
| registro-035 | vector | mismos fragmentos, otro orden | 0,000069 |
| registro-051 | vector | mismos fragmentos, otro orden | 0,000041 |
| registro-059 | vector | mismos fragmentos, otro orden | 0,000086 |
| registro-066 | vector, top 4 | mismos fragmentos, otro orden | 0,000363 |

### Causa

Las listas de la referencia se capturaron de una colección `rag_playas` cuyos vectores no son
los del paquete: el informe del 26 de diciembre (`control_captura.vectores_paquete_vs_captura`)
encontró 5862 de 5862 vectores distintos, con coseno mínimo 0,999608 y mediano 0,999992. Con los
vectores capturados las diferencias bajan de 10 a 1 (`registro-070`, carril vector).

Ese informe se generó contra una copia temporal de la colección (huella de vectores
`f1adebdef8229a05...`). La copia estaba en `/tmp` y se perdió al reiniciar el equipo; en las
colecciones locales revisadas el 27 de diciembre no apareció otra con esa huella. Por eso la
corrida actual solo tiene la fila de vectores del paquete.

### Para que la comparación sea posible

Hace falta una referencia nueva, capturada desde una colección cargada con los vectores del
paquete. `evaluation/comparar_rrf.py construir` arma la referencia a partir de los JSON de un
barrido, pero el barrido que los produce no está en el repositorio.

## Reproducir

Desde `rag/`, sin LLM. Lee los paquetes del repositorio y los vectores de consulta de
`~/.cache/atlas-eval-r5/vectores-consulta.json` (opción `--cache`); los que falten los calcula
con Ollama (`embeddinggemma`).

```bash
uv run --frozen python -m evaluation.comparar_gold \
  --salida evaluation/results/comparacion-gold
```

Con el estado descrito arriba, el resultado esperado es `Sin paridad: no se comparan paquetes`,
código de salida 1 y un `paridad.json` en la carpeta de salida. El comparador verifica los
hashes de cada paquete antes de usarlo.

La corrida del 27 de diciembre usó vectores de consulta ya calculados, sin descargas ni GPU;
esas condiciones no quedan registradas en el JSON. Versiones: Python 3.12.14, numpy 2.4.6,
rank-bm25 0.2.2, chromadb 1.5.9 (campo `entorno` de cada JSON).
