# Gold A — revisión documental de entrega v1.0

Paquete de datos `gold-a-c0f00d37730b`. Revisión documental externa v1.0, 28 de noviembre de 2026. **Datos y procedencia validados offline en la versión de preparación; documentación conciliada para revisión y autorización de integración. No está integrado, importado ni activado.**

## Contenido y origen

5.862 registros de 56 fuentes, con IDs, orden, cuerpos, metadata, inputs y vectores conservados respecto al candidato snapshot. La partición sigue siendo 5.860 vectores heredados del padre y dos generados en P2. Se preservan los tres pares duplicados históricos. La presente revisión no genera vectores ni cambia información documental.

`GOLD_A.jsonl.gz` conserva SHA-256 `c0f00d37730b36f7e65ce436c60eb59310ec895cfa77b6253f55a6893f871a6c`; la procedencia conserva `be26114abca63430856091c4ec1ef1e0639cbb253d91f79b4e07768b919b374a`. La versión del paquete identifica ese payload; v1.0 identifica esta revisión documental, con nuevos hashes de manifest y verificador.

El snapshot fuente tiene SHA-256 `3889fd6a6320494eb46119ae1c4a0f8dfdf592625d0ba1c3bb647970fdba928a`. Su descriptor completo está en el manifest. Las 56 copias físicas permanecen en el snapshot externo sellado: 55 coinciden con Git `58ef232` y una es el Carrero aprobado en P1/P3, con 130 IDs y solo dos summary corregidos. Esas copias no están incluidas en los cinco archivos del paquete. Deben conservarse para acreditar y conciliar el origen en una futura integración.

`source_commit` nulo es deliberado para las correcciones: el origen se acredita por los bytes del snapshot, sin inventar un commit. Las referencias históricas 323f de las otras fuentes y la base de materialización 58ef232 son conceptos distintos; se mantienen intactas.

## Validación acreditada

El verificador original pasó una sola vez con 5.862 registros, dimensión 768 y sin errores. La corrida inicial tuvo 34 aprobados y dos fallos de expectativa del control externo. Se conservó completa y se corrigió únicamente el arnés: seis controles posteriores pasaron; los 34 anteriores no se repitieron. Son **40 controles válidos aprobados**, sin afirmar que la primera corrida fuera totalmente verde.

Las evidencias cubren G04 y las doce abstenciones de Antioquia en JSON/SSE, filtros y procedencia. G04 explica la instancia no acreditada sin atribuir órdenes. Los positivos con el candidato real verifican el puente de copias equivalentes de Carrero, c100–c101–c102 del Plan Maestro: orden, tres citas visibles y metadata conservada. La admisión ordinaria de copias equivalentes sigue excluida por diseño; la ruta out_of_scope conserva su abstención.

La recuperación se suministró localmente y el enriquecedor fue sustituido en los tests. Los otros contratos usan fixtures sintéticos. No se evaluaron ranking híbrido, embeddings de consulta, generación real ni el pasaje real c104 mediante el fixture de copia/devolución. La prueba del antecedente permanece separada y pendiente.

El manifest identifica el cierre y los recibos históricos por sus hashes. El anexo `EVIDENCIA_VALIDACION.json`, conservado en la envoltura externa de esta revisión, incluye las evidencias seleccionadas íntegras y sus huellas; no forma parte de los cinco archivos del paquete ni es una dependencia del verificador. Esa evidencia corresponde al manifest y al verificador originales. **Este verificador solo cambia el valor documental de su PIN de estado; sus funciones permanecen idénticas. Esta revisión documental no ejecutó el verificador ni repitió pruebas.** El manifest registra esa distinción y sus nuevas huellas.

## Condiciones de entrega

El origen fuente y la validación acotada ya están acreditados. Falta revisar y autorizar la integración concreta de Gold, curación, inventarios y soportes. Las referencias operativas deben conciliarse conjuntamente si se autoriza que futuros despliegues seleccionen esta versión. El índice de la entrega externa organiza la propuesta de integración y la evidencia de soporte; esos documentos de trabajo no son dependencias del paquete. La colección desplegada sigue siendo la anterior; esta preparación no la consulta ni modifica.

Es un respaldo lógico, no una exportación física de Chroma ni una restauración probada. Importación, activación, persistencia y evaluación real requieren fases separadas. La reserva histórica de SQLite no se reparó. Se conservan P0–P3, snapshot, validación original, paquete padre y sus sellos. Main y corpus permanecen intactos. No hubo nuevas pruebas, consultas, AWS ni commit en esta conciliación.
