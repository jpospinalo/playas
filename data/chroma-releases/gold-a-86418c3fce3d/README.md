# Gold A con vigencia REMAC 5, r5

Paquete lógico de 5.878 registros. Conserva byte a byte el payload y la procedencia aprobados en el lab. Fecha de corte: 21 de diciembre de 2026. El empaquetado reutilizó los vectores aprobados.

La colección de despliegue `rag_playas_gold_a_86418c3fce3d` se deriva del payload. El restaurador crea esa colección si está ausente y valida por lectura. Las colecciones que ya existan permanecen disponibles. Un contenido diferente bajo el nombre reservado bloquea la restauración.

En el directorio raíz del repositorio, ejecute `python3 -I -S -B data/restore_gold_release.py --check` para verificar el paquete sin red. El verificador del paquete coteja huellas, cobertura, cuerpo, metadatos, texto de embedding y vectores con su procedencia. Los intervalos históricos se conservan para las consultas por fecha.

La referencia de recuperación de esta versión se verificó en el lab. El ensayo de activación de r5 quedó documentado en `atlas-reactivacion-r5-recibo-auditoria.zip`.

Las 49 referencias internas que conservan la huella histórica anterior al delta de resúmenes se mantienen intactas. Durante la preparación se cotejaron los 5.862 vectores heredados con el payload auditado del combinado, incluidos esos 49. La huella exterior de cada fila se verifica contra el vector del paquete.
