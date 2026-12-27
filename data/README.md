# Corpus y datos del proyecto

El corpus local versionado reúne documentos normativos y jurisprudenciales
sobre playas. Sus capas están en `documents/`; su presencia aquí no acredita
que coincidan con S3 o con el índice desplegado del RAG.

| Capa | Contenido |
|---|---|
| `documents/raw/` | Fuentes originales locales, incluidos extractos y copias Markdown |
| `documents/bronze/` | Texto Markdown, imágenes y sidecars de procesamiento |
| `documents/silver/` | Secciones documentales en JSONL |
| `documents/gold/` | Fragmentos y metadata de enriquecimiento en JSONL |

## Campos de Gold

Cada línea JSONL contiene el cuerpo del fragmento en `page_content` y sus
metadatos en `metadata`. El seccionado aporta la estructura documental y el
fragmentador conserva esa metadata y agrega los identificadores e índices
de cada fragmento.

| Campos | Función |
|---|---|
| `chunk_id` | Identificador estable del fragmento y clave de cotejo con la colección |
| `source`, `title`, `doc_type` | Referencia de origen, título documental y tipo (`jurisprudencia` o `normativa`) |
| `section_index`, `section_name`, `chunk_index`, `total_chunks_in_section` | Localización en la representación procesada |
| `section_heading`, `Corporación`, `Magistrado ponente`, `Radicado` | Encabezado e identificación de la pieza jurisprudencial |
| `Archivo`, `Nº`, `Partes procesales`, `Tema principal`, `RELACIÓN PLAYAS`, `CATEGORIA ANALISIS`, `TEMÁTICA` | Campos descriptivos presentes en parte de la jurisprudencia |
| `titulo`, `capitulo`, `articulo`, `articulo_titulo`, `norma` | Jerarquía de la normativa, identificación del artículo y rótulo de la norma cuando está respaldado |

Conservar los IDs e índices existentes al corregir el texto o la metadata. La
numeración admite huecos y el número de artículo se conserva como texto.
`source` suele referir al derivado Markdown. Para identificar el original,
consultar la asociación de capas del catálogo y el registro de curación.
`title` es el título del documento y `titulo` corresponde al nivel estructural
de la norma. El ponente identifica la pieza principal. Para atribuir una cita,
aclaración o salvamento, cotejar la voz en el cuerpo documental.

### Enriquecimiento de fragmentos

El enriquecedor genera estos tres campos por fragmento. Recibe el texto y,
cuando existen, `source`, `title`, `section_name`, `section_heading`,
`doc_type`, `titulo`, `capitulo` y `articulo` como contexto.

| Campo | Forma en Gold | Contenido |
|---|---|---|
| `summary` | Cadena | Resumen breve de lo que dice el fragmento |
| `keywords` | Lista de cadenas | Términos de búsqueda asociados al fragmento |
| `entities` | Lista de objetos con `type` y `text` | Menciones identificadas de personas, autoridades, lugares, fechas, normas u otras entidades |

El Gold seleccionado en `corpus` reúne 5.449 fragmentos. El enriquecimiento
sirve para localizar e interpretar el fragmento. Para validar una afirmación,
usar el pasaje y su fuente como evidencia.

### Representación en Chroma y uso en el RAG

- **Almacenamiento.** El ID del registro corresponde a `chunk_id` y el
  documento conserva `page_content`. La metadata conserva los valores
  escalares, omite `null` y serializa listas u objetos como cadenas JSON.
  `keywords_str` se obtiene al unir `keywords` con coma y espacio.
- **Recuperación.** La receta del vector documental antepone al cuerpo el
  encabezado normativo construido con `title` (o `norma`) y `articulo`,
  cuando corresponda, y agrega `keywords_str` y `summary` cuando tienen
  contenido. BM25 usa el cuerpo, las palabras clave y el resumen.
- **Respuesta.** El contexto del modelo incluye el cuerpo, `source`,
  `chunk_id`, campos de atribución según el tipo documental y el resumen
  auxiliar. Las entidades se conservan como metadata para inspección.

Consultar [el enriquecedor](../ingesta/ingest/splitter_and_enrich.py),
[la adaptación de metadatos](../rag/backend/rag/core/vectorstore.py) y
[el formato del contexto](../rag/backend/rag/core/tools.py).

## Registro descriptivo de curación

[corpus-curation.json](corpus-curation.json) relaciona cada fuente con su ruta,
huella, rótulo descriptivo, identidad, selección y evidencias. Sus rótulos son
propuestos y las identidades pueden seguir provisionales; no renombra archivos
ni es consumido directamente por la ingesta o el RAG.

Las notas fechadas conservan procedencia y decisiones. Deben leerse en conjunto
y en orden: una adición posterior puede cerrar o precisar una observación
anterior. Una nota antigua aislada no representa necesariamente un pendiente
actual. No eliminar esa trazabilidad ni copiar sus afirmaciones al corpus sin
un mapa de cambio sustentado.

## Catálogo vigente e inventario histórico

- [gold-catalogo.json](gold-catalogo.json): 63 fuentes, 5.449 fragmentos y sus capas.
- [gold-exclusiones.json](gold-exclusiones.json): retiros y conservación de originales.
- [GOLD-VERSIONES.json](GOLD-VERSIONES.json): versiones de contenido e índice.
- [Cierre del Gold](../rag/docs/gold-cierre/README.md): verificaciones, vigencia y límites.

[CORPUS_CATALOG.md](CORPUS_CATALOG.md) y [corpus-catalog.json](corpus-catalog.json)
son inventarios históricos de 56 fuentes y 5.862 fragmentos. Se conservan como
evidencia de esa fase. Los comandos históricos están en el
[inventario técnico local](../ingesta/docs/SCRIPTS.md#inventario-técnico-local).

## Entrega y reservas

Para una entrega coherente, compartir desde una misma versión del repositorio
`documents/`, este README, el catálogo vigente y sus registros vinculados.
Identificar la versión y comprobar sus huellas. Para recuperar la colección
se distribuye también el paquete Gold versionado.

El registro conserva las reservas de identidad, procedencia y selección. Hay
extractos, extensiones sin verificar, referencias discutidas y campos ausentes
o vacíos deliberados. No completar metadata por cuota, ampliar una selección
ni deducir vigencia jurídica a partir de un título. La curación técnica y el
enriquecimiento no certifican cobertura literal integral ni calidad medida de
las respuestas del RAG.

## Conservación y actualización

- Preservar originales, IDs, permisos y campos ajenos a cada reparación.
- Sustentar cada cambio con un mapa literal, evidencia local y verificación
  offline antes de actualizar el registro y, si corresponde, los inventarios.
- Mantener separados el corpus local, el export histórico de ChromaDB y el
  índice desplegado. Este último se actualiza mediante una operación distinta.

El pipeline de [ingesta](../ingesta/README.md) opera sobre prefijos S3
`data/<capa>/<tipo>/`, no sobre `data/documents/`. No ejecutar pipelines,
importaciones o reindexaciones para comprobar una edición documental.

También hay archivos operacionales en este directorio: los exports `*.jsonl.gz`,
el [importador de ChromaDB](import_to_chromadb.py) y `seed_users.sql`.
No forman parte de las capas documentales. Consultar
[su operación y efectos](../ingesta/docs/SCRIPTS.md) antes de utilizarlos.
Los dumps PostgreSQL de `backups/` son locales y no se versionan.

## Respaldo lógico Gold para recuperación

En `corpus` los scripts seleccionan [gold-a-f1f52a8d992d](chroma-releases/gold-a-f1f52a8d992d/README.md),
con 5.449 registros, para la colección `rag_playas_gold_a_f1f52a8d992d`.
En `corpus` y AWS el punto de vuelta es `gold-a-b83389e19163`. En el
laboratorio el punto de vuelta es `gold-a-67631958c4be`, con la r5
(`gold-a-86418c3fce3d`) como respaldo.

La [guía de respaldos](chroma-releases/README.md) detalla la comprobación
y conserva el historial de `gold-a-c0f00d37730b` y `gold-a-cc7bf44b54a9`.
Conservar juntos los cinco archivos de cada paquete.

## Ground truth

El banco activo es [legal-ground-truth-v0.1.json](../rag/evaluation/data/legal-ground-truth-v0.1.json),
**Esperando validación final**. El Excel
[legal-ground-truth-v0.2.xlsx](../rag/evaluation/data/legal-ground-truth-v0.2.xlsx)
es una fuente adicional y no sustituye automáticamente el JSON. Los contratos
y comandos de evaluación están en [Scripts del RAG](../rag/docs/SCRIPTS.md).
