# Arranque y vuelta del Gold combinado en el lab

El combinado quedó en servicio en el lab en la colección `lote_a_49_57_calidad_remac_dl2324_v1_aislada`. A 49+57 conserva su contenedor `atlas49-app` y su colección `lote_a_49_relatoria_57_aislada` como punto de vuelta. La sesión quedó registrada en el ZIP `c5547c1d…`.

## Restaurar el arranque tras reiniciar el lab

1. Verificar la identidad del lab, las imágenes registradas, el volumen existente de PostgreSQL y las colecciones de A y del combinado. Conservar los contenedores y el volumen.
2. Reponer los archivos del directorio temporal de montaje en `/dev/shm`, usando las rutas declaradas en los contenedores existentes. `backend.env` se monta como `/run/atlas/runtime.env`. Contiene la credencial autorizada de OpenAI, el modelo, la conexión a PostgreSQL y el secreto de firma de sesión. Tomar la credencial del archivo de entorno autorizado y transferirla por el canal cifrado del lab. Si se genera un secreto nuevo de sesión, las sesiones anteriores deben autenticarse de nuevo. `prueba.json`, montado en `/run/atlas/prueba.json`, contiene una credencial temporal y aleatoria para la comprobación de humo. Ambos archivos se montan en solo lectura y quedan con modo `0400` y el propietario del proceso de la aplicación. En el combinado, reponer también la copia montada de su procedencia y comprobar que su SHA-256 sea `e1db527d0ef5409aa7c891faf700b18492a68a422be12ed809fc5d56cc46a2f3`.
3. Si se perdió el archivo montado como `/run/secrets/postgres.password`, generar una clave nueva para el rol de servicio en ese montaje, con permisos restringidos a PostgreSQL. Arrancar PostgreSQL con su volumen existente, actualizar la contraseña de ese rol por la conexión administrativa local y comprobar el acceso autenticado por TCP. Usar la misma credencial en la conexión de `runtime.env`. Los comprobantes solo registran el resultado de las comprobaciones.
4. Arrancar los servicios de apoyo y usar la revisión prevista. A y el combinado comparten el puerto de servicio, así que solo uno de los dos backends debe estar activo. Comprobar `/api/ready` y el snapshot de 5.862 registros, la colección y la procedencia esperadas, HTTP 200 en inicio y 404 en la ruta de prueba. Si se reaprovisiona A como punto de vuelta, comprobar A00 antes de cualquier nueva activación.

## Contenedores y registro horario

El primer intento falló al leer `Entrypoint` antes de llamar a `docker create`. Por tanto, ese intento no creó un contenedor del combinado. Al cierre, el combinado quedó activo y quedó detenido únicamente el backend de A 49+57, conservado deliberadamente para la vuelta. Los cuatro servicios de apoyo listados en el recibo quedaron activos.

Las horas de inicio y fin de cada comando provienen del registro de ejecución del lab y se expresan en UTC.

| Comando | Inicio UTC | Fin UTC | Resultado |
| --- | --- | --- | --- |
| Reaprovisionamiento de archivos de arranque | 2026-12-22T01:20:39.961Z | 2026-12-22T01:20:44.961Z | Conforme |
| Primer intento | 2026-12-22T01:21:16.099Z | 2026-12-22T01:23:14.099Z | Bloqueado antes de crear el contenedor |
| Sesión de activación y vuelta | 2026-12-22T01:24:07.145Z | 2026-12-22T01:27:50.145Z | Conforme |
| Consulta de humo posterior | 2026-12-22T01:27:52.135Z | 2026-12-22T01:28:17.135Z | Conforme |

Dentro del segundo comando, el registro conserva el orden A00 previa → combinado → A00 de vuelta → comprobación corta del combinado. Las dos capturas A00 son idénticas byte a byte (`403218681f5ced34133690b640d04e79653ec7e69e0986c77fe7706c1c9e0e56`). El registro da las horas del comando que contiene las cuatro fases. No acredita horas individuales de cada captura.

En futuras corridas, registrar `inicio_utc`, `fin_utc` y el nombre de la fase al producir cada captura. Calcular la paridad sobre las listas, rutas y controles, y sellar el archivo completo, incluidos los tiempos.

## Comprobación en el próximo reinicio

1. Registrar qué rutas y montajes trae el lab al iniciar. Confirmar que la imagen, los volúmenes y las dos colecciones coincidan con el recibo.
2. Seguir el procedimiento de arranque desde el estado observado. Si faltan los archivos temporales, documentar qué archivo se regeneró y si la comprobación de acceso autenticado pasó.
3. Arrancar A, comprobar disponibilidad y reproducir A00. Confirmar en la revisión prevista los 5.862 registros, la procedencia y las rutas HTTP.
4. Dejar en el recibo los pasos que hicieron falta, con hora de inicio y fin en UTC y evidencia de la revisión disponible. Si faltó un paso o cambió una ruta, corregir esta guía con lo observado.

**Estado.** La restauración se verificó durante la sesión de activación. Queda pendiente seguir esta guía completa en el próximo reinicio programado del lab.
