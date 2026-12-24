# Respaldos lógicos Gold de Chroma

Los paquetes contienen documentos, metadata adaptada y vectores de respaldo.
En `corpus`, los scripts de despliegue y el restaurador seleccionan el Gold definitivo,
`gold-a-f1f52a8d992d`, en la colección
`rag_playas_gold_a_f1f52a8d992d`. El despliegue vectorial crea la colección
junto a la anterior. El despliegue de ECS verifica la colección y la
procedencia de la tarea activa.

## Paquetes

| Entrega | Función |
| --- | --- |
| [`gold-a-f1f52a8d992d`](gold-a-f1f52a8d992d/README.md) | Gold seleccionado con 5.449 registros, corte 2026-12-21. |
| [gold-a-67631958c4be](gold-a-67631958c4be/README.md) | Gold anterior de 5.449 registros, punto de vuelta del laboratorio. |
| [gold-a-b83389e19163](gold-a-b83389e19163/README.md) | Gold anterior en `corpus` y punto de vuelta en AWS, con 5.890 registros y corte 2026-12-21. |
| [gold-a-86418c3fce3d](gold-a-86418c3fce3d/README.md) | Punto de vuelta r5 con 5.878 registros y el mismo corte. |
| [gold-a-c0f00d37730b](gold-a-c0f00d37730b/README.md) | Respaldo documental actualizado con 5.862 registros, 5.860 vectores heredados de cc7 y dos P2, y dos resúmenes corregidos. Restauración aislada verificada. Sigue sin activar. |
| [gold-a-cc7bf44b54a9](gold-a-cc7bf44b54a9/README.md) | Selección histórica del despliegue: 5.862 registros, 5.852 vectores reutilizados y diez nuevos en esa revisión; once payloads actualizados. |
| [gold-a-769a847f096b](gold-a-769a847f096b/README.md) | Paquete padre y referencia de procedencia de los vectores reutilizados. |

Conservar juntos los cinco archivos de cada paquete: `GOLD_A.jsonl.gz`,
`PROCEDENCIA_GOLD_A.json`, `manifest.json`, `verificar_paquete.py` y
`README.md`. El verificador comprueba sus huellas. El README y el
manifiesto internos describen el estado al empaquetar.

La fuente documental histórica de cc7 corresponde a
`323fda951c74099fa92602b7ada634542b967ee3`; ese paquete se incorporó en
`9c5dc755e327ad02000f7721d08e8728c8f163f8`. Su historial de restauración se
conserva en las secciones operativas siguientes. Para cotejar campos e IDs,
consultar el [inventario y la descripción de Gold](../README.md).

## Respaldo documental c0f00d37730b

El origen se acredita mediante un snapshot de 56 fuentes cuyo descriptor está
embebido en el manifest. SHA-256 del snapshot:
`3889fd6a6320494eb46119ae1c4a0f8dfdf592625d0ba1c3bb647970fdba928a`.
Son 55 archivos coincidentes con la base Git `58ef232` y el Gold corregido de
Carrero aprobado, con 130 IDs. La base Git no se presenta como el commit de
las correcciones: su `source_commit` permanece nulo de forma deliberada.
Las 56 copias físicas se conservan fuera del paquete junto con sus evidencias;
el repositorio conserva las fuentes Gold correspondientes. No se deduplican
las representaciones de Carrero ni se resuelven reservas jurídicas.

Constancia de verificación lógica posterior al empaquetado de la revisión
documental v1.0: retorno 0, 5.862 registros, dimensión 768, 5.860 vectores
heredados y dos P2, tres pares duplicados históricos conservados.

| Archivo comprobado | SHA-256 |
| --- | --- |
| `manifest.json` | `bfb2d78c512ad412a2d886ea6332dcbae7c07aa542da93b76c73851f2e1b0d6b` |
| `verificar_paquete.py` | `f884612be77b096f4133008056a4ec6b5191e7982d8a5a54c4fd52fd06552a1f` |
| `GOLD_A.jsonl.gz` | `c0f00d37730b36f7e65ce436c60eb59310ec895cfa77b6253f55a6893f871a6c` |
| `PROCEDENCIA_GOLD_A.json` | `be26114abca63430856091c4ec1ef1e0639cbb253d91f79b4e07768b919b374a` |

Los README/manifiestos internos conservan el estado al empaquetar. La
comprobación de v1.0 aquí registrada ocurrió después: no se reescribieron
sus archivos para atribuirles una ejecución anterior. Se reutilizan 40 controles
offline válidos (34 iniciales más seis ajustados), sin repetirlos; dos fallos
de expectativa del arnés original se conservan en la evidencia externa. G04
explica la instancia no acreditada sin atribuir órdenes; las doce reservas de
Antioquia mantienen la abstención. Las citas del puente de copias equivalentes
de Carrero se cotejaron en JSON/SSE con recuperación local suministrada.
La admisión ordinaria de esas copias permanece excluida por diseño.

El anexo externo seleccionado y el cierre histórico del empaquetado están
identificados por sus hashes en `manifest.evidence`. Los tres pares duplicados
y la reserva histórica de SQLite se mantienen.

El 29 de noviembre de 2026 se restauró c0 en una colección aislada. Se
cotejaron los 5.862 IDs, cuerpos, metadatos y vectores bajo el contrato de
lectura verificado para esa imagen. El ensayo JSON/SSE aprobó el transporte
y conservó G04 y las doce abstenciones de Antioquia. La revisión semántica
rechazó la promoción por hallazgos de cobertura y atribución en Carrero y el
caso de erosión y contaminación. En ese ensayo se mantuvo `cc7` como selección.
La persistencia tras recrear el entorno sigue pendiente de comprobación.

Comprobación local del respaldo documental, sin servicios:

```sh
python3 -I -S -B data/chroma-releases/gold-a-c0f00d37730b/verificar_paquete.py
```

La selección de cc7 corresponde al despliegue histórico. El restaurador actual utiliza el Gold definitivo.

## Obtener y comprobar el respaldo seleccionado por el despliegue

Trabaja en una copia de la rama que vas a desplegar y registra el commit.
Este ejemplo usa la versión estable de `main`.

```sh
git clone --branch main --single-branch https://github.com/jpospinalo/playas.git playas-main
git -C playas-main rev-parse HEAD
python3 -I -S -B playas-main/data/chroma-releases/gold-a-cc7bf44b54a9/verificar_paquete.py
```

El verificador usa Python 3.11 o posterior y solo su biblioteca estándar.
Comprueba localmente archivos, registros, IDs, textos, metadata, vectores y
procedencia. Conservar los nombres y bytes de los cinco archivos al copiar el
paquete. Resolver cualquier error del verificador antes de restaurar.

## Restaurador del despliegue

El punto de entrada es [deploy_bastion_ec2.sh](../../scripts/deploy_bastion_ec2.sh).
Exige declarar `DEPLOY_BRANCH` (`main` o `corpus`) y usar una copia limpia
de esa rama cuyo `HEAD` coincida con el publicado. Comprueba el paquete antes
de crear recursos y clona la rama verificando el commit. La entrega se obtiene
del repositorio: no se copian automáticamente exports locales antiguos.

[restore_gold_release.py](../restore_gold_release.py) verifica y restaura la
entrega fija con Python 3.11 o posterior. Desde la raíz del repositorio se
puede comprobar el paquete local:

```sh
python3 -I -S -B data/restore_gold_release.py --check
```

Para preparar una colección ausente, el responsable confirma el servidor,
el espacio y el perfil de consulta. Ejecuta el comando de la sección
siguiente con `--execute` como único selector de modo y un recibo nuevo.
El restaurador carga los vectores del paquete en la colección versionada.
La restauración del Gold definitivo usa lotes de 200 en el orden del respaldo, igual que la importación auditada. Una restauración aislada con lotes de 25 verificó los registros y difirió en la lista HNSW del caso 007.
Si ya existe, la reutiliza únicamente cuando coincide completa. Ante una
carga parcial o una escritura incierta, cotejar el estado antes de continuar.

## Verificar una colección existente

Desde la raíz del repositorio y con acceso a los servicios, sustituir los
hosts y puertos de ejemplo por los que usa el backend. El restaurador
consulta `default_tenant/default_database` en Chroma. Guardar el recibo en
una carpeta privada nueva fuera del repositorio.

En AWS, realizar esta operación desde el bastion acreditado con los destinos
privados verificados. El cierre de acceso se describe en
[la guía de infraestructura](../../rag/infrastructure/README.md#red-privada-y-migraciones).
Para otro entorno, usar únicamente la vía local o el túnel aprobado por el
responsable. No sustituir una IP privada inaccesible por la pública ni ampliar
los grupos de seguridad. Cambiar solo la red no requiere ejecutar este
restaurador ni importar otra colección.

```sh
chroma_host='chroma.equipo.example'
chroma_port=8000
ollama_url='http://ollama.equipo.example:11434'
recibos="$(mktemp -d /tmp/atlas-gold.XXXXXX)"
python3 -I -S -B data/restore_gold_release.py --execute --verify-only \
  --host "$chroma_host" --port "$chroma_port" \
  --ollama-base-url "$ollama_url" --receipt "$recibos/verificacion.jsonl"
```

La comprobación en modo de lectura debe devolver `REUSED_VERIFIED`,
5.449 registros y `Chroma_writes: 0`. Coteja IDs, textos, metadata tipada,
vectores, configuración del índice y perfil del modelo. Guardar el recibo
con las evidencias operativas del equipo. Si falla, revisar el destino y el
resultado antes de conectar el RAG. La
[configuración del backend](../../rag/docs/DESPLIEGUE.md#conectar-el-rag-a-gold-a)
detalla las variables y la consulta de comprobación.

## Perfil y lectura vectorial

| Elemento | Contrato operativo acreditado para cc7 |
| --- | --- |
| Embeddings documentales | `embeddinggemma:latest`, digest `85462619ee721b466c5927d109d4cb765861907d5417b9109caebc4e614679f1` |
| Runtime de generación del respaldo | Ollama `0.40.13`, dimensión 768, contexto 2.048, parallel 1, batch/microbatch 2.048 |
| Runtime Chroma verificado | `chromadb/chroma:1.3.5`, Linux/AMD64 |
| ID de imagen verificado | `sha256:111a6bd768be19721f5b4e88567d0e1d1f5c2ab5161129e711c0a431e667b128` |
| Índice HNSW | cosine, `ef_construction=100`, `ef_search=100`, `max_neighbors=16`, `resize_factor=1.2`, `sync_threshold=1000` |

El lote final usa `ef_search=800` con los mismos lotes de 200 y demás parámetros del índice. La tabla conserva el perfil con que se acreditó el respaldo publicado.

El ID observado de imagen identifica el runtime acreditado; no es una instrucción de descarga. La receta y los hashes completos están en el manifiesto. Una etiqueta `latest` o una dimensión coincidente no prueban compatibilidad: las consultas sobre esta colección deben usar embeddings compatibles con ese perfil.

Los números JSON fuente, su transporte Float32 little-endian/Base64 y el readback HNSW tienen representaciones distintas. En el build acreditado se comparó la lectura con la transformación Float32 esperada; no se normalizó el respaldo ni se usaron vectores exportados de lectura como fuente. Si cambia imagen, arquitectura o implementación, revisar ese contrato antes de aceptar el readback; no ampliar tolerancias para producir un PASS.

## Relación con el despliegue existente

El bootstrap [deploy_bastion_ec2.sh](../../scripts/deploy_bastion_ec2.sh),
[el despliegue vectorial](../../vector-infraestructura/scripts/deploy.sh) y
[el despliegue ECS](../../rag/infrastructure/scripts/deploy.sh) comparten
la selección del Gold definitivo en `corpus`. La colección anterior `rag_playas`, el export de julio y el paquete
padre se conservan como históricos.

[import_to_chromadb.py](../import_to_chromadb.py) puede leer el formato del gzip, pero permite reutilizar una colección, borrarla con `--recreate` y continuar después de errores por lote. La cabecera de este paquete no fija host, puerto o colección: sin argumentos operativos explícitos el importador utiliza sus valores predeterminados. No ofrece las garantías de la recuperación supervisada acreditada.

Los scripts que descargan Ollama y `embeddinggemma:latest` no garantizan por sí
solos el perfil de esta tabla. Antes de aceptar la restauración, el restaurador
contrasta versión, digest, dimensión y contexto declarados por Ollama y se
detiene ante diferencias. Estas consultas no acreditan paralelismo, tamaños de
lote ni la identidad completa del runtime histórico. Consultar también
[Despliegue del RAG](../../rag/docs/DESPLIEGUE.md) y
[Scripts operacionales](../../rag/docs/SCRIPTS.md).

## Anexos de validación

Solicita estos anexos al responsable de datos. Se custodian fuera del
repositorio y las huellas permiten comprobar la copia recibida.

| Entrega | Archivo de referencia | SHA-256 |
| --- | --- | --- |
| `cc7bf44b54a9` | `archivo-validacion-gold-cc7bf44b54a9/validation.json` | `e7f18773ad45c4cc953cf4e25bd46dcf739b7acff735b14cb753b1f68c61a41b` |
| `c0f00d37730b` | `entrega-gold-a-c0f00d37730b-20261128-v1.0/EVIDENCIA_VALIDACION.json` | `4889e7347e48bd7494c9a5107d6d7db87e5bda97a9f666b16c9ff06d4e7b186c` |

El anexo de cc7 conserva las trazas en `evidence.jsonl.gz` junto a
`validation.json`. La entrega de c0 incluye `SELLO_ENTREGA.sha256` para
cotejar el resto de sus archivos. Para el paquete padre `769a847f096b`,
la copia de referencia sigue en Git.

## Evidencia operativa histórica de cc7bf44b54a9

Se restauraron los 5.862 registros en una colección aislada y se cotejaron
IDs, textos, metadata y vectores. Una consulta autenticada, con el backend
`517c399` y el modelo de embeddings restaurado, devolvió HTTP 200 y cuatro
fuentes que coincidieron con Gold. Para medir la cobertura de consultas y
el respaldo jurídico de las respuestas, usar el
[banco y las herramientas de evaluación](../../rag/docs/SCRIPTS.md#evaluación-del-rag).

El paquete recupera la colección lógica. Para consultar desde un entorno
nuevo, el equipo necesita también un Ollama con el modelo del perfil
verificado. El archivo `MODELO_OLLAMA_v1_1.tar` se restauró con éxito y su
SHA-256 es `29994bee6e99dd7519ba38f3cd089bf963fb6a21bf46a2eddba2d554978e247d`.
Solicitar al responsable la copia compartida del modelo y conservar por
separado PostgreSQL, sus interacciones, los secretos y los estados Terraform.
La operación de la infraestructura y el montaje persistente de Chroma se
documentan en
[infraestructura vectorial](../../vector-infraestructura/README.md#persistencia).
