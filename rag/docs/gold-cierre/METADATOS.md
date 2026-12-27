# Campos del Gold

Cada fila del respaldo exige `id`, `document`, `metadata` y `embedding`. Los metadatos obligatorios del perfil publicado son `chunk_id`, `doc_type`, `source`, `title`, `keywords_str` y `summary`. Los dos últimos admiten vacío. `chunk_id` coincide exactamente con `id`. Los demás campos son opcionales o condicionales según la fuente.

| Campos | Significado |
| --- | --- |
| `chunk_id`, `source`, `title`, `doc_type` | Identificador estable, fuente original, título de presentación y tipo de documento. |
| `section_index`, `section_name`, `section_heading`, `chunk_index`, `total_chunks_in_section` | Índice, rótulo y encabezado de la sección, y posición y total de fragmentos dentro de ella. |
| `norma`, `titulo`, `capitulo`, `articulo`, `articulo_titulo` | Identidad normativa y jerarquía del artículo. `norma` prevalece para identificar la disposición cuando existe. |
| `Corporación`, `Magistrado ponente`, `Radicado`, `Partes procesales` | Datos de atribución y referencia de una providencia o concepto cuando constan en la fuente. |
| `Archivo`, `Nº` | Referencia del archivo y numeración de la ficha jurisprudencial de origen. |
| `Tema principal`, `TEMÁTICA`, `CATEGORIA ANALISIS`, `RELACIÓN PLAYAS` | Clasificación temática y relación con playas heredadas de la ficha de origen. |
| `tipo_de_acto_o_pieza` | Identifica el tipo de pieza, por ejemplo un concepto. El rótulo de sección describe la función del fragmento dentro de ella. |
| `summary`, `keywords`, `keywords_str`, `entities` | Resumen auxiliar, palabras clave en sus representaciones almacenada y textual, y entidades extraídas. El cuerpo es la fuente de la cita. |
| `vigencia_cita` | Aviso visible en una cita. Puede existir sin filtro temporal para señalar una limitación o el uso histórico de una norma. |
| `vigencia_controlada`, `vigencia_estado`, `vigencia_inicio_num`, `vigencia_fin_exclusivo_num` | Indicador del filtro, estado y límites del intervalo. Los cuatro son obligatorios para un registro controlado. El extremo final es exclusivo y `100000000` representa un intervalo abierto. |
| `vigencia_acto`, `vigencia_articulo_acto`, `vigencia_articulo_relacionado`, `vigencia_grupo` | Acto y artículo que sustentan el cambio, artículo relacionado y grupo de versiones, cuando se documentaron. |
| `vigencia_diario_oficial`, `vigencia_fecha_publicacion`, `vigencia_inicio` | Diario Oficial, fecha de publicación y comienzo del intervalo en formato legible, cuando constan. |
