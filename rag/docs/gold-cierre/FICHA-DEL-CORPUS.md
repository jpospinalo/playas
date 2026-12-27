# Ficha del corpus de ATLAS

**Propósito.** Recuperar y citar fuentes para preguntas sobre playas, litorales, ocupación y uso público marítimo en Colombia. Apoya la consulta de normas y providencias. No certifica vigencia, sustituye asesoría jurídica, tramita permisos ni cubre los temas y anexos ausentes.

**Fuentes y composición.** Corte al 21 de diciembre de 2026. El [catálogo de 63 fuentes](../../../data/gold-catalogo.json) identifica el origen y las tres capas de 5,449 fragmentos. Normativa 1,325 y jurisprudencia, que incluye conceptos, 4,124. El [registro de normas anteriores](REGISTRO-NORMAS-ANTERIORES.csv) y las [exclusiones](../../../data/gold-exclusiones.json) documentan qué se retiró o quedó fuera de las respuestas.

**Campos.** Son obligatorios en todas las filas de metadata chunk_id, doc_type, keywords_str, source, summary, title. En el payload son obligatorios `id`, `document`, `metadata` y `embedding`. Los campos de atribución, jerarquía, resumen y vigencia se documentan en el [diccionario de metadatos](METADATOS.md). Los campos de vigencia controlada son obligatorios dentro de ese grupo.

**Comprobaciones.** El [manifiesto de versiones](../../../data/GOLD-VERSIONES.json) distingue contenido e índice. Cada nuevo respaldo pasa verificación de huellas y procedencia, [cotejo de tres capas y verificador de vigencia](README.md), y la medición de recuperación frente a la referencia aprobada.

**Límites y seguimiento.** Consulte los [límites y el calendario](README.md). Se propone a la persona responsable de producto de Atlas con apoyo jurídico. La designación queda por confirmar. Revisión trimestral y revisión extraordinaria ante cambios acreditados.

**Actualización y vuelta.** Acredite el acto y su fecha, registre los IDs afectados, conserve las fuentes históricas y genere una versión del contenido o del índice según el alcance. Mida el candidato aislado y solicite autorización antes del cambio. El Gold se restaura desde el [paquete lógico](../../../data/chroma-releases/README.md). Silver no permite regenerar el Gold auditado.
