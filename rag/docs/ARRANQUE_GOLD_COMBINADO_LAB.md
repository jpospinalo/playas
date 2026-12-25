# Arranque de la r5 y vuelta al Gold combinado en el lab

El punto de vuelta del Gold definitivo en el laboratorio es `gold-a-67631958c4be`.
La r5 (`gold-a-86418c3fce3d`) queda como respaldo. El 24 de diciembre se
reaprovisionaron los montajes temporales de r5 y se reprodujeron sus 96 listas y
tres terminales. Para iniciar el Gold definitivo tras un reinicio, monta
su propia procedencia con la huella del manifiesto. Consulta los puntos de
vuelta en [la guía de despliegue](DESPLIEGUE.md#vuelta-en-el-lab).

La r5 quedó en servicio en el lab con 5.878 registros y corte
`2026-12-21`. El Gold combinado conserva su colección
`lote_a_49_57_calidad_remac_dl2324_v1_aislada` y su backend
`atlas49-app-combinado` como punto de vuelta. El recibo de la reactivación
es `7e930af9…e619`. El arranque histórico del combinado queda
documentado en el recibo `c5547c1d…`.

## Reponer `PROCEDENCIA-R5.json`

1. Identificar la ruta anfitriona exacta del montaje de solo lectura de
   `/corpus/PROCEDENCIA_GOLD_A.json` en `atlas49-app-r5` con
   `docker inspect`, consultando solo `.Mounts`. La ruta actual termina
   en `/dev/shm/atlas49-activacion.3Y7VDv/PROCEDENCIA-R5.json`.
2. Recrear su directorio con permisos restringidos. Copiar el archivo
   `PROCEDENCIA_GOLD_A.json` del paquete versionado
   `data/chroma-releases/gold-a-86418c3fce3d/` o su copia en
   `/srv/atlas-referencia-a/ensayo-vigencia-remac5-r2/candidato/`.
   Verificar la huella
   `e6e98bfb02455dc7c6ea4549febaeea52f7d2d8d340a4862768fb48e1b8d56ad`
   antes de instalarlo con modo `0400` y el UID y GID del proceso de
   la aplicación, los mismos que los de `backend.env`.
3. Antes de ocupar los puertos de servicio, cotejar la revisión, la
   colección y el corte con el recibo de la r5. Tras el arranque,
   comprobar `legal_resolution_snapshot_verified records=5878`,
   `/api/ready`, HTTP 200 en inicio y 404 en la ruta de prueba.
   Si hay que volver, comprobar la colección y la procedencia del
   combinado y reproducir sus listas de referencia.

## Restaurar el arranque tras reiniciar el lab

1. Verificar la identidad del lab, las imágenes registradas, el volumen existente de PostgreSQL y las colecciones de A y del combinado. Conservar los contenedores y el volumen.
2. Reponer los archivos del directorio temporal de montaje en `/dev/shm`, usando las rutas declaradas en los contenedores existentes. `backend.env` se monta como `/run/atlas/runtime.env`. Contiene la credencial autorizada de OpenAI, el modelo, la conexión a PostgreSQL y el secreto de firma de sesión. Tomar la credencial del archivo de entorno autorizado y transferirla por el canal cifrado del lab. Si se genera un secreto nuevo de sesión, las sesiones anteriores deben autenticarse de nuevo. `prueba.json`, montado en `/run/atlas/prueba.json`, contiene una credencial temporal y aleatoria para la comprobación de humo. Ambos archivos se montan en solo lectura y quedan con modo `0400` y el propietario del proceso de la aplicación. En el combinado, reponer también la copia montada de su procedencia y comprobar que su SHA-256 sea `e1db527d0ef5409aa7c891faf700b18492a68a422be12ed809fc5d56cc46a2f3`.
3. Si se perdió el archivo montado como `/run/secrets/postgres.password`, generar una clave nueva para el rol de servicio en ese montaje, con permisos restringidos a PostgreSQL. Arrancar PostgreSQL con su volumen existente, actualizar la contraseña de ese rol por la conexión administrativa local y comprobar el acceso autenticado por TCP. Usar la misma credencial en la conexión de `runtime.env`. Los comprobantes solo registran el resultado de las comprobaciones.
4. Arrancar los servicios de apoyo y usar la revisión prevista. La r5, el combinado y A comparten el puerto de servicio. Arrancar solo el backend previsto y comprobar su disponibilidad, colección y procedencia. La r5 verifica 5.878 registros y el combinado verifica 5.862.

## Contenedores y registro horario del combinado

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

1. Registrar qué rutas y montajes trae el lab al iniciar. Confirmar las imágenes, volúmenes y colecciones de la r5 y del combinado con el recibo.
2. Seguir el procedimiento de arranque desde el estado observado. Si faltan los archivos temporales, documentar qué archivo se regeneró y si la comprobación de acceso autenticado pasó.
3. Arrancar la revisión prevista y comprobar sus rutas HTTP, colección, procedencia y conteo. Si el procedimiento incluye la vuelta al combinado, reproducir también sus listas archivadas.
4. Dejar en el recibo los pasos que hicieron falta, con hora de inicio y fin en UTC y evidencia de la revisión disponible. Si faltó un paso o cambió una ruta, corregir esta guía con lo observado.

**Estado.** Queda pendiente seguir esta guía completa en el próximo reinicio programado del lab.
